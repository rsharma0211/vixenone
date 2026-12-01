import csv
from datetime import datetime
from typing import Dict, List, Optional, TextIO
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.company import Company
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.schemas.trial import format_reference
from app.services.plan_service import _ensure_utc, current_utc_month_start

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")

FUNNEL_STAGE_ORDER: Dict[str, int] = {
    "enquiry_submitted": 1,
    "signup_completed": 2,
    "first_evaluation_completed": 3,
    "converted_to_paid": 4,
}
_RANK_TO_STAGE: Dict[int, str] = {rank: stage for stage, rank in FUNNEL_STAGE_ORDER.items()}

LEADS_CSV_HEADERS: List[str] = [
    "reference",
    "full_name",
    "company_name",
    "email",
    "phone",
    "designation",
    "country",
    "evaluation_area",
    "ip",
    "repeat_of_reference",
    "created_at",
    "email_status",
    "last_funnel_stage",
    "linked_account_id",
    "linked_account_plan",
    "linked_account_evaluations_total",
]

ACCOUNTS_CSV_HEADERS: List[str] = [
    "account_id",
    "company_name",
    "user_emails",
    "plan",
    "created_at",
    "trial_ends_at",
    "evaluations_used",
    "evaluation_limit",
    "evaluations_total",
    "plan_changed_at",
]


def sanitize_csv_text(value: Optional[str]) -> str:
    if not value:
        return ""
    if value[0] in _CSV_FORMULA_PREFIXES:
        return f"'{value}"
    return value


def _format_utc_iso(dt: Optional[datetime]) -> str:
    if dt is None:
        return ""
    return _ensure_utc(dt).isoformat()


async def build_leads_csv_rows(session: AsyncSession) -> List[List[str]]:
    leads_stmt = select(TrialLead).order_by(TrialLead.created_at.asc(), TrialLead.id.asc())
    leads = list((await session.execute(leads_stmt)).scalars().all())

    ref_by_lead_id: Dict[uuid.UUID, str] = {
        lead.id: format_reference(lead.reference_number) for lead in leads
    }

    company_ids = {lead.claimed_company_id for lead in leads if lead.claimed_company_id is not None}
    companies_by_id: Dict[uuid.UUID, Company] = {}
    if company_ids:
        comp_stmt = select(Company).where(Company.id.in_(company_ids))
        for comp in (await session.execute(comp_stmt)).scalars().all():
            companies_by_id[comp.id] = comp

    events_stmt = select(FunnelEvent).where(
        FunnelEvent.event_type.in_(tuple(FUNNEL_STAGE_ORDER.keys()))
    )
    lead_max_rank: Dict[uuid.UUID, int] = {}
    company_max_rank: Dict[uuid.UUID, int] = {}
    for event in (await session.execute(events_stmt)).scalars().all():
        rank = FUNNEL_STAGE_ORDER.get(event.event_type, 0)
        if rank == 0:
            continue
        if event.lead_id is not None:
            prev = lead_max_rank.get(event.lead_id, 0)
            if rank > prev:
                lead_max_rank[event.lead_id] = rank
        if event.company_id is not None:
            prev = company_max_rank.get(event.company_id, 0)
            if rank > prev:
                company_max_rank[event.company_id] = rank

    rows: List[List[str]] = []
    for lead in leads:
        company = (
            companies_by_id.get(lead.claimed_company_id)
            if lead.claimed_company_id is not None
            else None
        )
        repeat_ref = (
            ref_by_lead_id.get(lead.repeat_of_lead_id, "")
            if lead.repeat_of_lead_id is not None
            else ""
        )
        max_rank = lead_max_rank.get(lead.id, 0)
        if company is not None:
            max_rank = max(max_rank, company_max_rank.get(company.id, 0))
        last_stage = _RANK_TO_STAGE.get(max_rank, "")

        rows.append(
            [
                format_reference(lead.reference_number),
                sanitize_csv_text(lead.full_name),
                sanitize_csv_text(lead.company_name),
                sanitize_csv_text(lead.email),
                lead.phone,
                sanitize_csv_text(lead.designation),
                lead.country,
                lead.evaluation_area,
                lead.client_ip or "",
                repeat_ref,
                _format_utc_iso(lead.created_at),
                lead.notification_status,
                last_stage,
                str(company.id) if company is not None else "",
                company.plan if company is not None else "",
                str(company.evaluations_total) if company is not None else "",
            ]
        )
    return rows


async def build_accounts_csv_rows(session: AsyncSession) -> List[List[str]]:
    now_utc = _ensure_utc(clock.get_utc_now())
    month_start = current_utc_month_start(now_utc)

    companies_stmt = select(Company).order_by(Company.created_at.asc(), Company.id.asc())
    companies = list((await session.execute(companies_stmt)).scalars().all())

    users_stmt = select(User).order_by(User.created_at.asc(), User.email.asc(), User.id.asc())
    emails_by_company: Dict[uuid.UUID, List[str]] = {}
    for user in (await session.execute(users_stmt)).scalars().all():
        emails_by_company.setdefault(user.company_id, []).append(user.email)

    rows: List[List[str]] = []
    for company in companies:
        used = company.evaluations_used
        if company.plan == "paid":
            if (
                company.period_started_at is None
                or _ensure_utc(company.period_started_at) < month_start
            ):
                used = 0

        joined_emails = "; ".join(emails_by_company.get(company.id, []))
        rows.append(
            [
                str(company.id),
                sanitize_csv_text(company.name),
                sanitize_csv_text(joined_emails),
                company.plan,
                _format_utc_iso(company.created_at),
                _format_utc_iso(company.trial_ends_at),
                str(used),
                str(company.evaluation_limit) if company.evaluation_limit is not None else "",
                str(company.evaluations_total),
                _format_utc_iso(company.plan_changed_at),
            ]
        )
    return rows


def write_csv(output: TextIO, headers: List[str], rows: List[List[str]]) -> None:
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
