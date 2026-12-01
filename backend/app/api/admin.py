import io
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.auth import require_admin
from app.core.database import get_db
from app.models.user import User
from app.schemas.admin import (
    AdminAccountItem,
    AdminAccountsResponse,
    AdminAccountUser,
    AdminLeadItem,
    AdminLeadsResponse,
    AdminPlanChangeRequest,
    AdminPlanChangeResponse,
    AdminPlanSnapshot,
)
from app.services.admin_read_service import list_accounts, list_leads
from app.services.ops_export_service import (
    ACCOUNTS_CSV_HEADERS,
    LEADS_CSV_HEADERS,
    build_accounts_csv_rows,
    build_leads_csv_rows,
    write_csv,
)
from app.services.plan_change_service import (
    AccountSnapshot,
    PlanChangeError,
    end_paid,
    extend_trial,
    mark_paid,
)
from app.services.plan_service import _ensure_utc

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


def _to_plan_snapshot(snap: AccountSnapshot) -> AdminPlanSnapshot:
    return AdminPlanSnapshot(
        account_id=snap.account_id,
        company_name=snap.company_name,
        plan=snap.plan,  # type: ignore[arg-type]
        trial_ends_at=snap.trial_ends_at,
        evaluation_limit=snap.evaluation_limit,
        evaluations_used=snap.evaluations_used,
        evaluations_total=snap.evaluations_total,
        period_started_at=snap.period_started_at,
        plan_changed_at=snap.plan_changed_at,
    )


@router.get("/accounts", response_model=AdminAccountsResponse)
async def get_admin_accounts(
    db: AsyncSession = Depends(get_db),
) -> AdminAccountsResponse:
    records = await list_accounts(db, newest_first=True)
    return AdminAccountsResponse(
        accounts=[
            AdminAccountItem(
                account_id=r.account_id,
                company_name=r.company_name,
                user_emails=r.user_emails,
                users=[
                    AdminAccountUser(
                        user_id=u.user_id,
                        display_name=u.display_name,
                        email=u.email,
                        is_admin=u.is_admin,
                    )
                    for u in r.users
                ],
                plan=r.plan,  # type: ignore[arg-type]
                created_at=r.created_at,
                trial_ends_at=r.trial_ends_at,
                evaluations_used=r.evaluations_used,
                evaluation_limit=r.evaluation_limit,
                evaluations_total=r.evaluations_total,
                period_started_at=r.period_started_at,
                plan_changed_at=r.plan_changed_at,
                limit_resets_at=r.limit_resets_at,
                linked_lead_reference=r.linked_lead_reference,
                linked_lead_company_name=r.linked_lead_company_name,
            )
            for r in records
        ]
    )


@router.get("/leads", response_model=AdminLeadsResponse)
async def get_admin_leads(
    db: AsyncSession = Depends(get_db),
) -> AdminLeadsResponse:
    records = await list_leads(db, newest_first=True)
    return AdminLeadsResponse(
        leads=[
            AdminLeadItem(
                lead_id=r.lead_id,
                reference=r.reference,
                full_name=r.full_name,
                company_name=r.company_name,
                email=r.email,
                phone=r.phone,
                designation=r.designation,
                country=r.country,
                evaluation_area=r.evaluation_area,
                ip=r.ip,
                repeat_of_reference=r.repeat_of_reference,
                created_at=r.created_at,
                email_status=r.email_status,
                last_funnel_stage=r.last_funnel_stage,
                linked_account_id=r.linked_account_id,
                linked_account_plan=r.linked_account_plan,  # type: ignore[arg-type]
                linked_account_evaluations_total=r.linked_account_evaluations_total,
            )
            for r in records
        ]
    )


@router.post("/accounts/{account_id}/plan", response_model=AdminPlanChangeResponse)
async def post_admin_account_plan(
    account_id: uuid.UUID,
    payload: AdminPlanChangeRequest,
    admin_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminPlanChangeResponse:
    try:
        if payload.action == "mark-paid":
            if payload.limit is None:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "invalid_plan_change_request",
                        "message": "limit is required for mark-paid.",
                    },
                )
            result = await mark_paid(
                db,
                account_id=account_id,
                limit=payload.limit,
                apply=payload.apply,
            )
        elif payload.action == "extend-trial":
            if payload.days is None:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "invalid_plan_change_request",
                        "message": "days is required for extend-trial.",
                    },
                )
            result = await extend_trial(
                db,
                account_id=account_id,
                days=payload.days,
                apply=payload.apply,
            )
        else:
            result = await end_paid(
                db,
                account_id=account_id,
                apply=payload.apply,
            )
    except PlanChangeError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": exc.code,
                "message": exc.safe_reason or str(exc),
            },
        ) from exc

    if result.applied:
        logger.info(
            "admin_plan_change_applied admin_user_id=%s account_id=%s action=%s",
            admin_user.id,
            account_id,
            payload.action,
        )

    if result.event_type is None:
        raise RuntimeError("admin plan route received a result without event_type")

    return AdminPlanChangeResponse(
        before=_to_plan_snapshot(result.before),
        after=_to_plan_snapshot(result.after),
        action=payload.action,
        event_type=result.event_type,
        applied=result.applied,
    )


def _csv_response(csv_text: str, kind: str) -> Response:
    timestamp = _ensure_utc(clock.get_utc_now()).strftime("%Y%m%dT%H%M%SZ")
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="vixenone-{kind}-{timestamp}.csv"'
        },
    )


@router.get("/accounts.csv")
async def get_admin_accounts_csv(
    db: AsyncSession = Depends(get_db),
) -> Response:
    rows = await build_accounts_csv_rows(db)
    buf = io.StringIO()
    write_csv(buf, ACCOUNTS_CSV_HEADERS, rows)
    return _csv_response(buf.getvalue(), "accounts")


@router.get("/leads.csv")
async def get_admin_leads_csv(
    db: AsyncSession = Depends(get_db),
) -> Response:
    rows = await build_leads_csv_rows(db)
    buf = io.StringIO()
    write_csv(buf, LEADS_CSV_HEADERS, rows)
    return _csv_response(buf.getvalue(), "leads")
