import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session
from app.models.trial import TrialLead
from app.repositories.trial_lead_repo import TrialLeadRepository
from app.schemas.trial import format_reference
from app.services.mail_sender import MailMessage, MailSender, SmtpMailSender

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
RETRY_WAITS_SECONDS = (5, 15, 45)


def format_ist(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ist_dt = dt.astimezone(IST)
    return f"{ist_dt.day} {ist_dt.strftime('%b %Y, %H:%M IST')}"


def _sanitize_error(exc: Exception) -> str:
    msg = str(exc).strip()
    if settings.SMTP_PASSWORD:
        secret = settings.SMTP_PASSWORD.get_secret_value()
        if secret:
            msg = msg.replace(secret, "***")
    if len(msg) > 200:
        msg = msg[:200]
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


def _build_default_mail_sender() -> MailSender:
    assert settings.SMTP_HOST is not None
    return SmtpMailSender(
        host=settings.SMTP_HOST,
        port=settings.SMTP_PORT,
        username=settings.SMTP_USERNAME,
        password=settings.SMTP_PASSWORD.get_secret_value() if settings.SMTP_PASSWORD else None,
        timeout=10.0,
    )


async def _build_notification_message(
    session: AsyncSession, lead: TrialLead
) -> MailMessage:
    assert settings.LEAD_NOTIFY_TO is not None
    assert settings.SMTP_FROM is not None

    ref = format_reference(lead.reference_number)
    subject = f"New trial enquiry {ref}"
    if lead.repeat_of_lead_id is not None:
        subject += " (repeat)"

    lines = [
        f"Reference: {ref}",
        f"Full name: {lead.full_name}",
        f"Company: {lead.company_name}",
        f"Email: {lead.email}",
        f"Phone: {lead.phone}",
        f"Designation: {lead.designation}",
        f"Country: {lead.country}",
        f"Evaluation area: {lead.evaluation_area}",
        f"IP: {lead.client_ip or 'unknown'}",
        f"Created: {format_ist(lead.created_at)}",
        f"Consent version: {lead.consent_version}",
        f"Consent at: {format_ist(lead.consent_at)}",
    ]

    if lead.repeat_of_lead_id is not None:
        first_lead = await TrialLeadRepository.get_by_id(session, lead.repeat_of_lead_id)
        if first_lead is not None:
            lines.append(f"Repeat enquiry, first seen {format_reference(first_lead.reference_number)}")

    if lead.client_ip:
        ref_time = lead.created_at
        if ref_time.tzinfo is None:
            ref_time = ref_time.replace(tzinfo=timezone.utc)
        since = ref_time - timedelta(days=settings.TRIAL_ENQUIRY_IP_HINT_DAYS)
        same_ip_lead = await TrialLeadRepository.find_recent_same_ip_other_email(
            session,
            lead_id=lead.id,
            email=lead.email,
            client_ip=lead.client_ip,
            since=since,
        )
        if same_ip_lead is not None:
            lines.append(f"Same network as {format_reference(same_ip_lead.reference_number)}")

    return MailMessage(
        to_addr=settings.LEAD_NOTIFY_TO,
        from_addr=settings.SMTP_FROM,
        reply_to=lead.email,
        subject=subject,
        body="\n".join(lines),
    )


async def send_lead_notification(
    lead_id: uuid.UUID,
    *,
    session_factory: Callable[[], AsyncSession] = async_session,
    mail_sender: Optional[MailSender] = None,
) -> bool:
    async with session_factory() as session:
        lead = await TrialLeadRepository.get_by_id(session, lead_id)
        if lead is None:
            logger.warning("Trial lead not found for notification lead_id=%s", lead_id)
            return False

        ref = format_reference(lead.reference_number)

        if not settings.is_smtp_configured:
            logger.warning(
                "SMTP not configured; skipping notification lead_id=%s reference=%s",
                lead.id,
                ref,
            )
            lead.notification_status = "failed"
            lead.notification_last_error = "smtp_not_configured"
            await session.commit()
            return False

        sender = mail_sender or _build_default_mail_sender()
        message = await _build_notification_message(session, lead)

        total_attempts = 1 + len(RETRY_WAITS_SECONDS)
        for attempt_idx in range(total_attempts):
            lead.notification_attempts += 1
            try:
                await sender.send(message)
                lead.notification_status = "sent"
                lead.notified_at = datetime.now(timezone.utc)
                lead.notification_last_error = None
                await session.commit()
                logger.info(
                    "Trial lead notification sent lead_id=%s reference=%s",
                    lead.id,
                    ref,
                )
                return True
            except Exception as exc:  # noqa: BLE001
                lead.notification_last_error = _sanitize_error(exc)
                if attempt_idx < len(RETRY_WAITS_SECONDS):
                    await session.commit()
                    await asyncio.sleep(RETRY_WAITS_SECONDS[attempt_idx])
                else:
                    lead.notification_status = "failed"
                    await session.commit()
                    logger.error(
                        "Trial lead notification failed lead_id=%s reference=%s error_type=%s",
                        lead.id,
                        ref,
                        type(exc).__name__,
                    )
                    return False

    return False
