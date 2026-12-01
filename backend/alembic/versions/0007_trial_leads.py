"""create trial_leads and funnel_events tables

Revision ID: 0007
Revises: 0006_phase4_analysis
Create Date: 2026-12-01 10:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: Union[str, None] = "0006_phase4_analysis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE SEQUENCE trial_leads_reference_number_seq AS BIGINT START WITH 1 INCREMENT BY 1"
    )

    op.create_table(
        "trial_leads",
        sa.Column(
            "id",
            sa.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "reference_number",
            sa.BigInteger(),
            server_default=sa.text("nextval('trial_leads_reference_number_seq')"),
            nullable=False,
        ),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("company_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("phone", sa.Text(), nullable=False),
        sa.Column("designation", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.Column("evaluation_area", sa.Text(), nullable=False),
        sa.Column("client_ip", sa.Text(), nullable=True),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consent_version", sa.Text(), nullable=False),
        sa.Column("repeat_of_lead_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "notification_status",
            sa.Text(),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "notification_attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("notification_last_error", sa.Text(), nullable=True),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_company_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "country IN ('india', 'uae', 'other')",
            name="ck_trial_leads_country",
        ),
        sa.CheckConstraint(
            "evaluation_area IN ('housekeeping', 'maintenance', 'security', 'other_procurement')",
            name="ck_trial_leads_evaluation_area",
        ),
        sa.CheckConstraint(
            "notification_status IN ('pending', 'sent', 'failed')",
            name="ck_trial_leads_notification_status",
        ),
        sa.ForeignKeyConstraint(["claimed_company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(["repeat_of_lead_id"], ["trial_leads.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference_number"),
    )
    op.create_index(op.f("ix_trial_leads_email"), "trial_leads", ["email"], unique=False)
    op.create_index(op.f("ix_trial_leads_created_at"), "trial_leads", ["created_at"], unique=False)
    op.create_index(op.f("ix_trial_leads_client_ip"), "trial_leads", ["client_ip"], unique=False)

    op.create_table(
        "funnel_events",
        sa.Column(
            "id",
            sa.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("lead_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column("company_id", sa.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('enquiry_submitted', 'signup_completed', 'first_evaluation_completed', 'converted_to_paid')",
            name="ck_funnel_events_event_type",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["trial_leads.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_funnel_events_lead_id"), "funnel_events", ["lead_id"], unique=False)
    op.create_index(op.f("ix_funnel_events_company_id"), "funnel_events", ["company_id"], unique=False)
    op.create_index(op.f("ix_funnel_events_event_type"), "funnel_events", ["event_type"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_funnel_events_event_type"), table_name="funnel_events")
    op.drop_index(op.f("ix_funnel_events_company_id"), table_name="funnel_events")
    op.drop_index(op.f("ix_funnel_events_lead_id"), table_name="funnel_events")
    op.drop_table("funnel_events")

    op.drop_index(op.f("ix_trial_leads_client_ip"), table_name="trial_leads")
    op.drop_index(op.f("ix_trial_leads_created_at"), table_name="trial_leads")
    op.drop_index(op.f("ix_trial_leads_email"), table_name="trial_leads")
    op.drop_table("trial_leads")

    op.execute("DROP SEQUENCE IF EXISTS trial_leads_reference_number_seq")
