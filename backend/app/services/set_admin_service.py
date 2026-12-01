from dataclasses import dataclass
import logging
from typing import Literal, Optional
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import Company
from app.models.user import User

logger = logging.getLogger(__name__)

SetAdminAction = Literal["grant", "revoke"]


class SetAdminError(Exception):
    """Raised when set-admin target lookup or arguments are invalid."""


@dataclass(frozen=True)
class SetAdminResult:
    user_id: uuid.UUID
    account_id: uuid.UUID
    action: SetAdminAction
    previous_is_admin: bool
    new_is_admin: bool
    changed: bool
    applied: bool


async def _lookup_user(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
) -> User:
    if (email is None) == (account_id is None):
        raise SetAdminError("Specify exactly one of email or account_id.")

    if email is not None:
        normalized = email.strip().lower()
        if not normalized:
            raise SetAdminError("Email must not be empty.")
        stmt = select(User).where(func.lower(func.trim(User.email)) == normalized)
    else:
        company_res = await session.execute(select(Company).where(Company.id == account_id))
        if company_res.scalar_one_or_none() is None:
            raise SetAdminError("No company found matching target.")
        stmt = select(User).where(User.company_id == account_id)

    result = await session.execute(stmt)
    users = list(result.scalars().all())
    if len(users) == 0:
        raise SetAdminError("No user found matching target.")
    if len(users) > 1:
        raise SetAdminError("Multiple users found matching target; expected exactly one.")
    return users[0]


async def set_admin(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    action: SetAdminAction,
    apply: bool = False,
) -> SetAdminResult:
    if action not in ("grant", "revoke"):
        raise SetAdminError("Invalid action; expected grant or revoke.")

    user = await _lookup_user(session, email=email, account_id=account_id)
    target_is_admin = action == "grant"
    previous_is_admin = bool(user.is_admin)
    changed = previous_is_admin != target_is_admin

    if not changed:
        logger.info(
            "set_admin user_id=%s account_id=%s action=%s changed=false applied=false",
            user.id,
            user.company_id,
            action,
        )
        return SetAdminResult(
            user_id=user.id,
            account_id=user.company_id,
            action=action,
            previous_is_admin=previous_is_admin,
            new_is_admin=target_is_admin,
            changed=False,
            applied=False,
        )

    if apply:
        user.is_admin = target_is_admin
        user.updated_at = func.now()
        await session.commit()
        await session.refresh(user)

    logger.info(
        "set_admin user_id=%s account_id=%s action=%s changed=true applied=%s",
        user.id,
        user.company_id,
        action,
        str(apply).lower(),
    )
    return SetAdminResult(
        user_id=user.id,
        account_id=user.company_id,
        action=action,
        previous_is_admin=previous_is_admin,
        new_is_admin=target_is_admin,
        changed=True,
        applied=apply,
    )
