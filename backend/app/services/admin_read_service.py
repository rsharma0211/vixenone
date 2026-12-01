from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.company import Company
from app.models.trial import FunnelEvent, TrialLead
from app.models.user import User
from app.schemas.trial import format_reference
from app.services.plan_service import (
    _ensure_utc,
    current_utc_month_start,
    next_utc_month_start,
)

FUNNEL_STAGE_ORDER: Dict[str, int] = {
    "enquiry_submitted": 1,
    "signup_completed": 2,
    "first_evaluation_completed": 3,
    "converted_to_paid": 4,
}
_RANK_TO_STAGE: Dict[int, str] = {rank: stage for stage, rank in FUNNEL_STAGE_ORDER.items()}


@dataclass(frozen=True)
class AdminAccountUserRecord:
    user_id: uuid.UUID
    display_name: str
    email: str
    is_admin: bool


@dataclass(frozen=True)
class AdminAccountRecord:
    account_id: uuid.UUID
    company_name: Optional[str]
    user_emails: List[str]
    users: List[AdminAccountUserRecord]
    plan: str
    created_at: datetime
    trial_ends_at: Optional[datetime]
    evaluations_used: int
    evaluation_limit: Optional[int]
    evaluations_total: int
    period_started_at: Optional[datetime]
    plan_changed_at: Optional[datetime]
    limit_resets_at: Optional[datetime]
    linked_lead_reference: Optional[str]
    linked_lead_company_name: Optional[str]


@dataclass(frozen=True)
class AdminLeadRecord:
    lead_id: uuid.UUID
    reference: str
    full_name: str
    company_name: str
    email: str
    phone: str
    designation: str
    country: str
    evaluation_area: str
    ip: Optional[str]
    repeat_of_reference: Optional[str]
    created_at: datetime
    email_status: str
    last_funnel_stage: Optional[str]
    linked_account_id: Optional[uuid.UUID]
    linked_account_plan: Optional[str]
    linked_account_evaluations_total: Optional[int]


def _optional_utc(dt: Optional[datetime]) -> Optional[datetime]:
    return _ensure_utc(dt) if dt is not None else None


async def list_accounts(
    session: AsyncSession,
    *,
    newest_first: bool = True,
) -> List[AdminAccountRecord]:
    now_utc = _ensure_utc(clock.get_utc_now())
    month_start = current_utc_month_start(now_utc)

    order_cols = (
        (Company.created_at.desc(), Company.id.desc())
        if newest_first
        else (Company.created_at.asc(), Company.id.asc())
    )
    companies_stmt = select(Company).order_by(*order_cols)
    companies = list((await session.execute(companies_stmt)).scalars().all())

    users_stmt = select(User).order_by(User.created_at.asc(), User.email.asc(), User.id.asc())
    emails_by_company: Dict[uuid.UUID, List[str]] = {}
    users_by_company: Dict[uuid.UUID, List[AdminAccountUserRecord]] = {}
    for user in (await session.execute(users_stmt)).scalars().all():
        emails_by_company.setdefault(user.company_id, []).append(user.email)
        users_by_company.setdefault(user.company_id, []).append(
            AdminAccountUserRecord(
                user_id=user.id,
                display_name=user.display_name,
                email=user.email,
                is_admin=bool(user.is_admin),
            )
        )

    linked_leads_stmt = (
        select(TrialLead)
        .where(TrialLead.claimed_company_id.is_not(None))
        .order_by(TrialLead.created_at.desc(), TrialLead.id.desc())
    )
    latest_lead_by_company: Dict[uuid.UUID, TrialLead] = {}
    for lead in (await session.execute(linked_leads_stmt)).scalars().all():
        if lead.claimed_company_id is not None and lead.claimed_company_id not in latest_lead_by_company:
            latest_lead_by_company[lead.claimed_company_id] = lead

    records: List[AdminAccountRecord] = []
    for company in companies:
        used = company.evaluations_used
        limit_resets_at: Optional[datetime] = None
        if company.plan == "paid":
            if (
                company.period_started_at is None
                or _ensure_utc(company.period_started_at) < month_start
            ):
                used = 0
            limit_resets_at = next_utc_month_start(now_utc)

        if company.plan == "internal":
            linked_lead_reference = None
            linked_lead_company_name = None
        else:
            linked_lead = latest_lead_by_company.get(company.id)
            linked_lead_reference = (
                format_reference(linked_lead.reference_number) if linked_lead is not None else None
            )
            linked_lead_company_name = (
                linked_lead.company_name if linked_lead is not None else None
            )

        records.append(
            AdminAccountRecord(
                account_id=company.id,
                company_name=company.name,
                user_emails=emails_by_company.get(company.id, []),
                users=users_by_company.get(company.id, []),
                plan=company.plan,
                created_at=_ensure_utc(company.created_at),
                trial_ends_at=_optional_utc(company.trial_ends_at),
                evaluations_used=used,
                evaluation_limit=company.evaluation_limit,
                evaluations_total=company.evaluations_total,
                period_started_at=_optional_utc(company.period_started_at),
                plan_changed_at=_optional_utc(company.plan_changed_at),
                limit_resets_at=limit_resets_at,
                linked_lead_reference=linked_lead_reference,
                linked_lead_company_name=linked_lead_company_name,
            )
        )
    return records


async def list_leads(
    session: AsyncSession,
    *,
    newest_first: bool = True,
) -> List[AdminLeadRecord]:
    order_cols = (
        (TrialLead.created_at.desc(), TrialLead.id.desc())
        if newest_first
        else (TrialLead.created_at.asc(), TrialLead.id.asc())
    )
    leads_stmt = select(TrialLead).order_by(*order_cols)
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

    records: List[AdminLeadRecord] = []
    for lead in leads:
        company = (
            companies_by_id.get(lead.claimed_company_id)
            if lead.claimed_company_id is not None
            else None
        )
        if company is not None and company.plan == "internal":
            continue
        repeat_ref = (
            ref_by_lead_id.get(lead.repeat_of_lead_id)
            if lead.repeat_of_lead_id is not None
            else None
        )
        max_rank = lead_max_rank.get(lead.id, 0)
        if company is not None:
            max_rank = max(max_rank, company_max_rank.get(company.id, 0))
        last_stage = _RANK_TO_STAGE.get(max_rank)

        records.append(
            AdminLeadRecord(
                lead_id=lead.id,
                reference=format_reference(lead.reference_number),
                full_name=lead.full_name,
                company_name=lead.company_name,
                email=lead.email,
                phone=lead.phone,
                designation=lead.designation,
                country=lead.country,
                evaluation_area=lead.evaluation_area,
                ip=lead.client_ip,
                repeat_of_reference=repeat_ref,
                created_at=_ensure_utc(lead.created_at),
                email_status=lead.notification_status,
                last_funnel_stage=last_stage,
                linked_account_id=company.id if company is not None else None,
                linked_account_plan=company.plan if company is not None else None,
                linked_account_evaluations_total=(
                    company.evaluations_total if company is not None else None
                ),
            )
        )
    return records
