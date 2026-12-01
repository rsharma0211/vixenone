from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any, Callable, Dict, Optional, Tuple
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.company import Company
from app.models.trial import TrialLead
from app.models.user import User
from app.repositories.trial_lead_repo import TrialLeadRepository
from app.services.plan_service import _ensure_utc, current_utc_month_start

logger = logging.getLogger(__name__)


class PlanChangeError(Exception):
    """Raised when a plan change is refused or the target account is invalid."""

    def __init__(
        self,
        message: str,
        *,
        safe_reason: Optional[str] = None,
        code: str = "plan_change_refused",
        status_code: int = 409,
    ) -> None:
        super().__init__(message)
        self.safe_reason = safe_reason
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class AccountSnapshot:
    account_id: uuid.UUID
    company_name: Optional[str]
    plan: str
    trial_ends_at: Optional[datetime]
    evaluation_limit: Optional[int]
    evaluations_used: int
    evaluations_total: int
    period_started_at: Optional[datetime]
    plan_changed_at: Optional[datetime]


@dataclass(frozen=True)
class PlanChangeResult:
    before: AccountSnapshot
    after: AccountSnapshot
    action: str
    event_type: Optional[str]
    applied: bool


def _snapshot(company: Company) -> AccountSnapshot:
    return AccountSnapshot(
        account_id=company.id,
        company_name=company.name,
        plan=company.plan,
        trial_ends_at=_ensure_utc(company.trial_ends_at) if company.trial_ends_at is not None else None,
        evaluation_limit=company.evaluation_limit,
        evaluations_used=company.evaluations_used,
        evaluations_total=company.evaluations_total,
        period_started_at=_ensure_utc(company.period_started_at) if company.period_started_at is not None else None,
        plan_changed_at=_ensure_utc(company.plan_changed_at) if company.plan_changed_at is not None else None,
    )


def _preview_snapshot(before: AccountSnapshot, updates: Dict[str, Any]) -> AccountSnapshot:
    return AccountSnapshot(
        account_id=before.account_id,
        company_name=before.company_name,
        plan=updates.get("plan", before.plan),
        trial_ends_at=updates.get("trial_ends_at", before.trial_ends_at),
        evaluation_limit=updates.get("evaluation_limit", before.evaluation_limit),
        evaluations_used=updates.get("evaluations_used", before.evaluations_used),
        evaluations_total=before.evaluations_total,
        period_started_at=updates.get("period_started_at", before.period_started_at),
        plan_changed_at=updates.get("plan_changed_at", before.plan_changed_at),
    )


async def lookup_company_by_email(session: AsyncSession, email: str) -> Company:
    normalized = email.strip().lower()
    if not normalized:
        raise PlanChangeError("Email must not be empty.")

    stmt = (
        select(User.company_id)
        .where(func.lower(func.trim(User.email)) == normalized)
        .distinct()
    )
    res = await session.execute(stmt)
    company_ids = list(res.scalars().all())

    if len(company_ids) == 0:
        raise PlanChangeError(
            f"No account found for {normalized}.",
            safe_reason="No account found for email.",
        )
    if len(company_ids) > 1:
        raise PlanChangeError(
            f"Multiple accounts found for {normalized}; expected exactly one.",
            safe_reason="Multiple accounts found for email; expected exactly one.",
        )

    comp_stmt = select(Company).where(Company.id == company_ids[0])
    company = (await session.execute(comp_stmt)).scalar_one_or_none()
    if company is None:
        raise PlanChangeError(
            f"No account found for {normalized}.",
            safe_reason="No account found for email.",
        )

    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )

    return company


async def lookup_company_by_id(session: AsyncSession, account_id: uuid.UUID) -> Company:
    comp_stmt = select(Company).where(Company.id == account_id)
    company = (await session.execute(comp_stmt)).scalar_one_or_none()
    if company is None:
        raise PlanChangeError(
            f"No account found for {account_id}.",
            code="account_not_found",
            status_code=404,
        )
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )
    return company


async def _find_most_recent_linked_lead_id(
    session: AsyncSession, company_id: uuid.UUID
) -> Optional[uuid.UUID]:
    stmt = (
        select(TrialLead.id)
        .where(TrialLead.claimed_company_id == company_id)
        .order_by(TrialLead.created_at.desc(), TrialLead.id.desc())
        .limit(1)
    )
    res = await session.execute(stmt)
    return res.scalar_one_or_none()


def _compute_mark_paid(
    company: Company, limit: int, now_utc: datetime
) -> Tuple[Dict[str, Any], str]:
    if limit < 1:
        raise PlanChangeError("Monthly limit must be at least 1.")
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )

    if company.plan in ("trial", "ended"):
        return (
            {
                "plan": "paid",
                "evaluation_limit": limit,
                "evaluations_used": 0,
                "period_started_at": current_utc_month_start(now_utc),
                "plan_changed_at": now_utc,
            },
            "converted_to_paid",
        )
    if company.plan == "paid":
        return (
            {
                "evaluation_limit": limit,
                "plan_changed_at": now_utc,
            },
            "quota_changed",
        )
    raise PlanChangeError(
        f"mark-paid cannot be applied to plan {company.plan}.",
        code="invalid_plan_for_action",
        status_code=409,
    )


def _compute_extend_trial(
    company: Company, days: int, now_utc: datetime
) -> Tuple[Dict[str, Any], str]:
    if days < 1 or days > 90:
        raise PlanChangeError("Days must be between 1 and 90.")
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )
    if company.plan != "trial":
        raise PlanChangeError(
            f"extend-trial needs plan trial; this account is {company.plan}.",
            code="invalid_plan_for_action",
            status_code=409,
        )

    if company.trial_ends_at is not None:
        current_end = _ensure_utc(company.trial_ends_at)
        base = max(now_utc, current_end)
    else:
        base = now_utc

    return (
        {
            "trial_ends_at": base + timedelta(days=days),
            "plan_changed_at": now_utc,
        },
        "trial_extended",
    )


def _compute_end_paid(
    company: Company, now_utc: datetime
) -> Tuple[Dict[str, Any], str]:
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )
    if company.plan != "paid":
        raise PlanChangeError(
            f"end-paid needs plan paid; this account is {company.plan}.",
            code="invalid_plan_for_action",
            status_code=409,
        )

    return (
        {
            "plan": "ended",
            "plan_changed_at": now_utc,
        },
        "paid_ended",
    )


def _compute_mark_internal(
    company: Company, now_utc: datetime
) -> Tuple[Dict[str, Any], Optional[str]]:
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )
    if company.plan not in ("trial", "paid", "ended"):
        raise PlanChangeError(
            f"mark-internal cannot be applied to plan {company.plan}.",
            code="invalid_plan_for_action",
            status_code=409,
        )

    return (
        {
            "plan": "internal",
            "evaluation_limit": None,
            "trial_ends_at": None,
            "period_started_at": None,
            "evaluations_used": 0,
            "plan_changed_at": now_utc,
        },
        None,
    )


async def _execute_plan_change(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    action: str,
    apply: bool,
    compute_fn: Callable[[Company, datetime], Tuple[Dict[str, Any], Optional[str]]],
) -> PlanChangeResult:
    if (email is None) == (account_id is None):
        raise PlanChangeError("Provide exactly one of email or account_id.")

    now_utc = _ensure_utc(clock.get_utc_now())
    if account_id is not None:
        looked_up = await lookup_company_by_id(session, account_id)
    else:
        assert email is not None
        looked_up = await lookup_company_by_email(session, email)

    if not apply:
        before = _snapshot(looked_up)
        updates, event_type = compute_fn(looked_up, now_utc)
        after = _preview_snapshot(before, updates)
        logger.info("plan_change_preview action=%s account_id=%s", action, before.account_id)
        return PlanChangeResult(
            before=before,
            after=after,
            action=action,
            event_type=event_type,
            applied=False,
        )

    lock_stmt = select(Company).where(Company.id == looked_up.id).with_for_update()
    company = (await session.execute(lock_stmt)).scalar_one_or_none()
    if company is None:
        raise PlanChangeError(
            "Account not found.",
            code="account_not_found",
            status_code=404,
        )
    if company.plan == "internal":
        raise PlanChangeError(
            "Internal accounts cannot be modified.",
            code="internal_account",
            status_code=409,
        )

    before = _snapshot(company)
    updates, event_type = compute_fn(company, now_utc)

    for field, value in updates.items():
        setattr(company, field, value)

    try:
        if event_type is not None:
            lead_id = await _find_most_recent_linked_lead_id(session, company.id)
            await TrialLeadRepository.add_funnel_event(
                session,
                event_type=event_type,
                lead_id=lead_id,
                company_id=company.id,
            )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await session.refresh(company)
    after = _snapshot(company)
    logger.info("plan_change_applied action=%s account_id=%s", action, company.id)
    return PlanChangeResult(
        before=before,
        after=after,
        action=action,
        event_type=event_type,
        applied=True,
    )


async def mark_paid(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    limit: int,
    apply: bool = True,
) -> PlanChangeResult:
    return await _execute_plan_change(
        session,
        email=email,
        account_id=account_id,
        action="mark-paid",
        apply=apply,
        compute_fn=lambda comp, now: _compute_mark_paid(comp, limit, now),
    )


async def extend_trial(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    days: int,
    apply: bool = True,
) -> PlanChangeResult:
    return await _execute_plan_change(
        session,
        email=email,
        account_id=account_id,
        action="extend-trial",
        apply=apply,
        compute_fn=lambda comp, now: _compute_extend_trial(comp, days, now),
    )


async def end_paid(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    apply: bool = True,
) -> PlanChangeResult:
    return await _execute_plan_change(
        session,
        email=email,
        account_id=account_id,
        action="end-paid",
        apply=apply,
        compute_fn=lambda comp, now: _compute_end_paid(comp, now),
    )


async def mark_internal(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    account_id: Optional[uuid.UUID] = None,
    apply: bool,
) -> PlanChangeResult:
    return await _execute_plan_change(
        session,
        email=email,
        account_id=account_id,
        action="mark-internal",
        apply=apply,
        compute_fn=lambda comp, now: _compute_mark_internal(comp, now),
    )
