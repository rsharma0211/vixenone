import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, Sequence, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TrialLead(Base):
    __tablename__ = "trial_leads"
    __table_args__ = (
        CheckConstraint("country IN ('india', 'uae', 'other')", name="ck_trial_leads_country"),
        CheckConstraint(
            "evaluation_area IN ('housekeeping', 'maintenance', 'security', 'other_procurement')",
            name="ck_trial_leads_evaluation_area",
        ),
        CheckConstraint(
            "notification_status IN ('pending', 'sent', 'failed')",
            name="ck_trial_leads_notification_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    reference_number: Mapped[int] = mapped_column(
        BigInteger,
        Sequence("trial_leads_reference_number_seq"),
        unique=True,
        nullable=False,
        server_default=text("nextval('trial_leads_reference_number_seq')"),
    )
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    company_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    phone: Mapped[str] = mapped_column(Text, nullable=False)
    designation: Mapped[str] = mapped_column(Text, nullable=False)
    country: Mapped[str] = mapped_column(Text, nullable=False)
    evaluation_area: Mapped[str] = mapped_column(Text, nullable=False)
    client_ip: Mapped[Optional[str]] = mapped_column(Text, nullable=True, index=True)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consent_version: Mapped[str] = mapped_column(Text, nullable=False)
    repeat_of_lead_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trial_leads.id"),
        nullable=True,
    )
    notification_status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    notification_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    notification_last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_company_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("companies.id"),
        nullable=True,
    )
    claimed_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=True,
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )


FUNNEL_EVENT_TYPES = (
    "enquiry_submitted",
    "signup_completed",
    "first_evaluation_completed",
    "converted_to_paid",
    "trial_extended",
    "quota_changed",
    "paid_ended",
)


class FunnelEvent(Base):
    __tablename__ = "funnel_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('enquiry_submitted', 'signup_completed', 'first_evaluation_completed', 'converted_to_paid', 'trial_extended', 'quota_changed', 'paid_ended')",
            name="ck_funnel_events_event_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    lead_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trial_leads.id"),
        nullable=True,
        index=True,
    )
    company_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("companies.id"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
