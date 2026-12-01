import uuid
from datetime import datetime
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.trial import FunnelEvent, TrialLead


class TrialLeadRepository:
    @staticmethod
    async def get_by_id(session: AsyncSession, lead_id: uuid.UUID) -> Optional[TrialLead]:
        stmt = select(TrialLead).where(TrialLead.id == lead_id)
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    @staticmethod
    async def find_recent_duplicate_by_email(
        session: AsyncSession, email: str, since: datetime
    ) -> Optional[TrialLead]:
        stmt = (
            select(TrialLead)
            .where(TrialLead.email == email, TrialLead.created_at >= since)
            .order_by(TrialLead.created_at.desc(), TrialLead.id.desc())
            .limit(1)
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    @staticmethod
    async def find_oldest_by_email(
        session: AsyncSession, email: str
    ) -> Optional[TrialLead]:
        stmt = (
            select(TrialLead)
            .where(TrialLead.email == email)
            .order_by(TrialLead.created_at.asc(), TrialLead.id.asc())
            .limit(1)
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    @staticmethod
    async def find_recent_same_ip_other_email(
        session: AsyncSession,
        *,
        lead_id: uuid.UUID,
        email: str,
        client_ip: str,
        since: datetime,
    ) -> Optional[TrialLead]:
        stmt = (
            select(TrialLead)
            .where(
                TrialLead.client_ip == client_ip,
                TrialLead.email != email,
                TrialLead.id != lead_id,
                TrialLead.created_at >= since,
            )
            .order_by(TrialLead.created_at.desc(), TrialLead.id.desc())
            .limit(1)
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    @staticmethod
    async def create_lead(
        session: AsyncSession,
        *,
        full_name: str,
        company_name: str,
        email: str,
        phone: str,
        designation: str,
        country: str,
        evaluation_area: str,
        client_ip: Optional[str],
        consent_at: datetime,
        consent_version: str,
        repeat_of_lead_id: Optional[uuid.UUID],
    ) -> TrialLead:
        lead = TrialLead(
            full_name=full_name,
            company_name=company_name,
            email=email,
            phone=phone,
            designation=designation,
            country=country,
            evaluation_area=evaluation_area,
            client_ip=client_ip,
            consent_at=consent_at,
            consent_version=consent_version,
            repeat_of_lead_id=repeat_of_lead_id,
            notification_status="pending",
            notification_attempts=0,
        )
        session.add(lead)
        await session.flush()
        return lead

    @staticmethod
    async def add_funnel_event(
        session: AsyncSession,
        *,
        event_type: str,
        lead_id: Optional[uuid.UUID] = None,
        company_id: Optional[uuid.UUID] = None,
    ) -> FunnelEvent:
        event = FunnelEvent(
            event_type=event_type,
            lead_id=lead_id,
            company_id=company_id,
        )
        session.add(event)
        await session.flush()
        return event

    @staticmethod
    async def get_by_id_for_update(
        session: AsyncSession, lead_id: uuid.UUID
    ) -> Optional[TrialLead]:
        stmt = select(TrialLead).where(TrialLead.id == lead_id).with_for_update()
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    @staticmethod
    async def list_failed_notifications(session: AsyncSession) -> List[TrialLead]:
        stmt = (
            select(TrialLead)
            .where(TrialLead.notification_status == "failed")
            .order_by(TrialLead.created_at.asc())
        )
        res = await session.execute(stmt)
        return list(res.scalars().all())
