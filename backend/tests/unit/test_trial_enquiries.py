import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import async_session
from app.main import app
from app.models.trial import FunnelEvent, TrialLead
from app.schemas.trial import format_reference
from app.services import trial_notification_service
from app.services.mail_sender import MailMessage
from app.services.trial_lead_service import rate_limiter
from app.cli.resend_trial_notifications import resend_failed_notifications

client = TestClient(app)


class FakeMailSender:
    """Fake mail sender that records messages and decides failures by message content."""

    def __init__(self, fail_if_contains: Optional[str] = None) -> None:
        self.messages: List[MailMessage] = []
        self.fail_if_contains = fail_if_contains

    async def send(self, message: MailMessage) -> None:
        self.messages.append(message)
        if self.fail_if_contains and (
            self.fail_if_contains in message.subject
            or self.fail_if_contains in message.body
        ):
            raise RuntimeError("Simulated SMTP delivery failure")


def _valid_payload(**overrides) -> dict:
    data = {
        "full_name": "  Asha Nair  ",
        "company_name": "  Acme Facilities Pvt Ltd  ",
        "email": "  Asha.Nair@Example.COM ",
        "phone": " +91 98200-12345 ",
        "designation": "  Facilities Head ",
        "country": "india",
        "evaluation_area": "housekeeping",
        "consent": True,
        "website": "",
    }
    data.update(overrides)
    return data


async def _cleanup_trial_tables() -> None:
    async with async_session() as session:
        await session.execute(delete(FunnelEvent))
        await session.execute(delete(TrialLead))
        await session.commit()


@pytest.fixture(autouse=True)
def clean_trial_state(monkeypatch):
    asyncio.run(_cleanup_trial_tables())
    asyncio.run(rate_limiter.reset())
    monkeypatch.setattr(trial_notification_service, "RETRY_WAITS_SECONDS", (0, 0, 0))
    yield
    asyncio.run(_cleanup_trial_tables())
    asyncio.run(rate_limiter.reset())


@pytest.fixture
def configured_smtp(monkeypatch):
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "mailer")
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "SMTP_PASSWORD", SecretStr("super-secret-smtp-pass"))
    monkeypatch.setattr(settings, "SMTP_FROM", "noreply@vixenone.test")
    monkeypatch.setattr(settings, "LEAD_NOTIFY_TO", "leads@vixenone.test")


def test_valid_lead_creates_row_event_and_sends_notification(monkeypatch, configured_smtp):
    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    resp = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(),
        headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    lead_id = uuid.UUID(body["lead_id"])
    assert body["reference"].startswith("VXT-")
    assert len(body["reference"]) == 10

    async def verify_db():
        async with async_session() as session:
            lead = await session.get(TrialLead, lead_id)
            assert lead is not None
            assert lead.full_name == "Asha Nair"
            assert lead.company_name == "Acme Facilities Pvt Ltd"
            assert lead.email == "asha.nair@example.com"
            assert lead.phone == "+91 98200-12345"
            assert lead.designation == "Facilities Head"
            assert lead.country == "india"
            assert lead.evaluation_area == "housekeeping"
            assert lead.consent_version == settings.TRIAL_CONSENT_VERSION
            assert lead.client_ip == "203.0.113.10"
            assert lead.notification_status == "sent"
            assert lead.notification_attempts == 1
            assert lead.notified_at is not None

            events = (
                await session.execute(
                    select(FunnelEvent).where(FunnelEvent.lead_id == lead_id)
                )
            ).scalars().all()
            assert len(events) == 1
            assert events[0].event_type == "enquiry_submitted"

    asyncio.run(verify_db())
    assert len(fake_sender.messages) == 1
    msg = fake_sender.messages[0]
    assert msg.to_addr == "leads@vixenone.test"
    assert msg.from_addr == "noreply@vixenone.test"
    assert msg.reply_to == "asha.nair@example.com"
    assert body["reference"] in msg.subject
    assert "IST" in msg.body


@pytest.mark.parametrize(
    "field,value",
    [
        ("full_name", "A"),
        ("full_name", "A" * 101),
        ("company_name", "C"),
        ("company_name", "C" * 151),
        ("designation", "D"),
        ("designation", "D" * 101),
        ("email", "not-an-email"),
        ("email", "a" * 245 + "@example.com"),
        ("phone", "12345"),
        ("phone", "1" * 21),
        ("phone", "+91-abc-1234"),
        ("country", "singapore"),
        ("evaluation_area", "catering"),
        ("consent", False),
    ],
)
def test_field_validation_returns_422_naming_field(field, value):
    resp = client.post("/api/trial-enquiries", json=_valid_payload(**{field: value}))
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert any(field in err["loc"] for err in detail)


def test_unknown_field_returns_422():
    resp = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(extra_field="unexpected"),
    )
    assert resp.status_code == 422


def test_honeypot_filled_returns_200_and_saves_nothing(monkeypatch, configured_smtp):
    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    resp = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(website="https://spam.example.com"),
        headers={"X-Forwarded-For": "203.0.113.20"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["reference"] == "VXT-000000"
    uuid.UUID(body["lead_id"])

    async def verify_empty():
        async with async_session() as session:
            leads = (await session.execute(select(TrialLead))).scalars().all()
            events = (await session.execute(select(FunnelEvent))).scalars().all()
            assert len(leads) == 0
            assert len(events) == 0

    asyncio.run(verify_empty())
    assert len(fake_sender.messages) == 0


def test_rate_limit_blocks_6th_request_from_same_ip_only(monkeypatch, configured_smtp):
    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    for i in range(5):
        resp = client.post(
            "/api/trial-enquiries",
            json=_valid_payload(email=f"user{i}@example.com"),
            headers={"X-Forwarded-For": "198.51.100.5"},
        )
        assert resp.status_code == 200

    resp6 = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="user5@example.com"),
        headers={"X-Forwarded-For": "198.51.100.5"},
    )
    assert resp6.status_code == 429
    detail = resp6.json()["detail"]
    assert detail["code"] == "rate_limited"
    assert "leads@vixenone.test" in detail["message"]

    # Another IP still passes
    resp_other = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="other@example.com"),
        headers={"X-Forwarded-For": "198.51.100.6"},
    )
    assert resp_other.status_code == 200


def test_duplicate_inside_and_outside_window(monkeypatch, configured_smtp):
    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    now = datetime.now(timezone.utc)
    inside_created = now - timedelta(hours=23, minutes=59)

    async def insert_lead(created_at: datetime, email: str) -> TrialLead:
        async with async_session() as session:
            lead = TrialLead(
                full_name="Existing User",
                company_name="Existing Co",
                email=email,
                phone="+91 9820000001",
                designation="Manager",
                country="india",
                evaluation_area="housekeeping",
                client_ip="198.51.100.10",
                consent_at=created_at,
                consent_version="2026-12-01",
                notification_status="sent",
                created_at=created_at,
            )
            session.add(lead)
            await session.commit()
            await session.refresh(lead)
            return lead

    first_lead = asyncio.run(insert_lead(inside_created, "dup@example.com"))
    first_ref = format_reference(first_lead.reference_number)

    # Inside 24h window -> returns existing lead, no new row, no new message
    resp_dup = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="DUP@Example.com"),
        headers={"X-Forwarded-For": "198.51.100.11"},
    )
    assert resp_dup.status_code == 200
    assert resp_dup.json()["lead_id"] == str(first_lead.id)
    assert resp_dup.json()["reference"] == first_ref
    assert len(fake_sender.messages) == 0

    # Outside 24h window (24h01m old) -> new row with repeat_of_lead_id
    outside_created = now - timedelta(hours=24, minutes=1)
    old_lead = asyncio.run(insert_lead(outside_created, "repeat@example.com"))
    old_ref = format_reference(old_lead.reference_number)

    resp_repeat = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="repeat@example.com"),
        headers={"X-Forwarded-For": "198.51.100.12"},
    )
    assert resp_repeat.status_code == 200
    repeat_id = uuid.UUID(resp_repeat.json()["lead_id"])
    assert repeat_id != old_lead.id

    async def verify_repeat():
        async with async_session() as session:
            lead = await session.get(TrialLead, repeat_id)
            assert lead is not None
            assert lead.repeat_of_lead_id == old_lead.id

    asyncio.run(verify_repeat())
    assert len(fake_sender.messages) == 1
    msg = fake_sender.messages[0]
    assert "(repeat)" in msg.subject
    assert f"Repeat enquiry, first seen {old_ref}" in msg.body


def test_ip_hint_within_and_outside_30_days(monkeypatch, configured_smtp):
    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    now = datetime.now(timezone.utc)

    async def insert_ip_lead(created_at: datetime, email: str, ip: str) -> TrialLead:
        async with async_session() as session:
            lead = TrialLead(
                full_name="Peer User",
                company_name="Peer Co",
                email=email,
                phone="+91 9820000002",
                designation="Director",
                country="uae",
                evaluation_area="security",
                client_ip=ip,
                consent_at=created_at,
                consent_version="2026-12-01",
                notification_status="sent",
                created_at=created_at,
            )
            session.add(lead)
            await session.commit()
            await session.refresh(lead)
            return lead

    # 31 days ago -> no hint
    asyncio.run(insert_ip_lead(now - timedelta(days=31), "old@example.com", "203.0.113.50"))
    resp1 = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="new1@example.com"),
        headers={"X-Forwarded-For": "203.0.113.50"},
    )
    assert resp1.status_code == 200
    assert "Same network as" not in fake_sender.messages[-1].body

    # Within 30 days -> hint present
    recent_lead = asyncio.run(
        insert_ip_lead(now - timedelta(days=5), "recent@example.com", "203.0.113.51")
    )
    recent_ref = format_reference(recent_lead.reference_number)
    resp2 = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="new2@example.com"),
        headers={"X-Forwarded-For": "203.0.113.51"},
    )
    assert resp2.status_code == 200
    assert f"Same network as {recent_ref}" in fake_sender.messages[-1].body


def test_notification_retries_and_smtp_not_configured(monkeypatch, caplog):
    # 1. SMTP not configured -> failed with smtp_not_configured, no send call
    monkeypatch.setattr(settings, "SMTP_HOST", None)
    monkeypatch.setattr(settings, "SMTP_FROM", None)
    monkeypatch.setattr(settings, "LEAD_NOTIFY_TO", None)

    fake_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: fake_sender,
    )

    resp = client.post(
        "/api/trial-enquiries",
        json=_valid_payload(email="nosmtp@example.com"),
        headers={"X-Forwarded-For": "203.0.113.70"},
    )
    assert resp.status_code == 200
    lead_id = uuid.UUID(resp.json()["lead_id"])

    async def verify_no_smtp():
        async with async_session() as session:
            lead = await session.get(TrialLead, lead_id)
            assert lead is not None
            assert lead.notification_status == "failed"
            assert lead.notification_last_error == "smtp_not_configured"
            assert lead.notification_attempts == 0

    asyncio.run(verify_no_smtp())
    assert len(fake_sender.messages) == 0

    # 2. SMTP configured, fake fails 4 times -> status failed, attempts 4
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "SMTP_FROM", "noreply@vixenone.test")
    monkeypatch.setattr(settings, "LEAD_NOTIFY_TO", "leads@vixenone.test")
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "SMTP_PASSWORD", SecretStr("secret-pw-999"))

    failing_sender = FakeMailSender(fail_if_contains="failme@example.com")
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: failing_sender,
    )

    with caplog.at_level(logging.INFO):
        resp2 = client.post(
            "/api/trial-enquiries",
            json=_valid_payload(email="failme@example.com"),
            headers={"X-Forwarded-For": "203.0.113.71"},
        )
    assert resp2.status_code == 200
    lead2_id = uuid.UUID(resp2.json()["lead_id"])

    async def verify_failed():
        async with async_session() as session:
            lead = await session.get(TrialLead, lead2_id)
            assert lead is not None
            assert lead.notification_status == "failed"
            assert lead.notification_attempts == 4
            assert lead.notification_last_error is not None
            assert "RuntimeError" in lead.notification_last_error

    asyncio.run(verify_failed())
    assert len(failing_sender.messages) == 4

    # Verify no password and no prospect email in captured logs
    log_text = caplog.text
    assert "secret-pw-999" not in log_text
    assert "failme@example.com" not in log_text
    assert "nosmtp@example.com" not in log_text

    # 3. Resend failed notifications ops command
    succeeding_sender = FakeMailSender()
    monkeypatch.setattr(
        trial_notification_service,
        "_build_default_mail_sender",
        lambda: succeeding_sender,
    )
    sent, still_failed = asyncio.run(resend_failed_notifications())
    assert sent == 2
    assert still_failed == 0
