import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Deque, Dict, Optional

from fastapi import BackgroundTasks, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.config import settings
from app.core.ip import get_client_ip
from app.models.user import User
from app.repositories.company_repo import CompanyRepository
from app.repositories.trial_lead_repo import TrialLeadRepository
from app.schemas.trial import TrialEnquiryCreate, TrialEnquiryResponse, format_reference
from app.services.trial_notification_service import send_lead_notification

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    async def check_and_record(
        self, key: str, *, limit: int, window_seconds: int
    ) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True

    async def reset(self) -> None:
        async with self._lock:
            self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


class TrialLeadService:
    @staticmethod
    async def submit_enquiry(
        session: AsyncSession,
        request: Request,
        payload: TrialEnquiryCreate,
        background_tasks: BackgroundTasks,
    ) -> TrialEnquiryResponse:
        client_ip = get_client_ip(request)

        allowed = await rate_limiter.check_and_record(
            client_ip or "unknown",
            limit=settings.TRIAL_ENQUIRY_RATE_LIMIT,
            window_seconds=settings.TRIAL_ENQUIRY_RATE_WINDOW_SECONDS,
        )
        if not allowed:
            base_msg = "Too many requests. Please try again in a few minutes, or email us."
            message = (
                f"{base_msg} ({settings.LEAD_NOTIFY_TO})"
                if settings.LEAD_NOTIFY_TO
                else base_msg
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"code": "rate_limited", "message": message},
            )

        if payload.website:
            logger.info("honeypot")
            return TrialEnquiryResponse(
                lead_id=uuid.uuid4(),
                reference="VXT-000000",
            )

        now_utc = datetime.now(timezone.utc)
        dup_since = now_utc - timedelta(hours=settings.TRIAL_ENQUIRY_DUPLICATE_HOURS)
        existing = await TrialLeadRepository.find_recent_duplicate_by_email(
            session, payload.email, dup_since
        )
        if existing is not None:
            ref = format_reference(existing.reference_number)
            logger.info("duplicate reference=%s", ref)
            return TrialEnquiryResponse(
                lead_id=existing.id,
                reference=ref,
            )

        oldest: Optional[uuid.UUID] = None
        older_lead = await TrialLeadRepository.find_oldest_by_email(session, payload.email)
        if older_lead is not None:
            oldest = older_lead.id

        lead = await TrialLeadRepository.create_lead(
            session,
            full_name=payload.full_name,
            company_name=payload.company_name,
            email=payload.email,
            phone=payload.phone,
            designation=payload.designation,
            country=payload.country,
            evaluation_area=payload.evaluation_area,
            client_ip=client_ip,
            consent_at=now_utc,
            consent_version=settings.TRIAL_CONSENT_VERSION,
            repeat_of_lead_id=oldest,
        )
        await TrialLeadRepository.add_funnel_event(
            session,
            event_type="enquiry_submitted",
            lead_id=lead.id,
        )
        await session.commit()

        ref = format_reference(lead.reference_number)
        logger.info("Trial enquiry created lead_id=%s reference=%s", lead.id, ref)

        background_tasks.add_task(send_lead_notification, lead.id)

        return TrialEnquiryResponse(
            lead_id=lead.id,
            reference=ref,
        )

    @staticmethod
    async def claim_lead(
        session: AsyncSession,
        user: User,
        lead_id_raw: str,
    ) -> None:
        try:
            lead_uuid = uuid.UUID(lead_id_raw)
        except ValueError:
            logger.info("Trial lead claim ignored invalid_uuid lead_id=%s", lead_id_raw)
            return

        lead = await TrialLeadRepository.get_by_id_for_update(session, lead_uuid)
        if lead is None:
            logger.info("Trial lead claim ignored not_found lead_id=%s", lead_uuid)
            return

        ref = format_reference(lead.reference_number)
        company = await CompanyRepository.get_or_create_for_user(session, user)

        if lead.claimed_company_id is not None:
            if lead.claimed_company_id == company.id:
                return
            logger.info("Trial lead claim ignored already_claimed reference=%s", ref)
            return

        lead.claimed_company_id = company.id
        lead.claimed_user_id = user.id
        lead.claimed_at = clock.get_utc_now()
        await TrialLeadRepository.add_funnel_event(
            session,
            event_type="signup_completed",
            lead_id=lead.id,
            company_id=company.id,
        )
        await session.commit()
