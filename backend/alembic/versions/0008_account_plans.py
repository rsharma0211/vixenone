"""add account plans, trial_leads.claimed_user_id, and funnel event types

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-01 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add plan columns to companies (plan nullable first for backfill)
    op.add_column("companies", sa.Column("plan", sa.Text(), nullable=True))
    op.add_column(
        "companies",
        sa.Column("plan_changed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "companies",
        sa.Column("trial_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "companies",
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "companies",
        sa.Column("period_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "companies",
        sa.Column("evaluation_limit", sa.Integer(), nullable=True),
    )
    op.add_column(
        "companies",
        sa.Column(
            "evaluations_used",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "companies",
        sa.Column(
            "evaluations_total",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )

    # Backfill existing companies to internal and set evaluations_total
    op.execute(
        """
        UPDATE companies c
        SET plan = 'internal',
            evaluations_total = COALESCE((
                SELECT COUNT(*)
                FROM evaluations e
                JOIN users u ON u.id = e.user_id
                WHERE u.company_id = c.id
            ), 0)
        """
    )

    op.alter_column("companies", "plan", nullable=False)
    op.create_check_constraint(
        "ck_companies_plan",
        "companies",
        "plan IN ('trial', 'paid', 'internal', 'ended')",
    )

    # 2. Add claimed_user_id to trial_leads
    op.add_column(
        "trial_leads",
        sa.Column("claimed_user_id", sa.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_trial_leads_claimed_user_id_users",
        "trial_leads",
        "users",
        ["claimed_user_id"],
        ["id"],
    )

    # 3. Expand funnel_events event_type check constraint
    op.drop_constraint(
        "ck_funnel_events_event_type",
        "funnel_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_funnel_events_event_type",
        "funnel_events",
        "event_type IN ('enquiry_submitted', 'signup_completed', 'first_evaluation_completed', 'converted_to_paid', 'trial_extended', 'quota_changed', 'paid_ended')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_funnel_events_event_type",
        "funnel_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_funnel_events_event_type",
        "funnel_events",
        "event_type IN ('enquiry_submitted', 'signup_completed', 'first_evaluation_completed', 'converted_to_paid')",
    )

    op.drop_constraint(
        "fk_trial_leads_claimed_user_id_users",
        "trial_leads",
        type_="foreignkey",
    )
    op.drop_column("trial_leads", "claimed_user_id")

    op.drop_constraint("ck_companies_plan", "companies", type_="check")
    op.drop_column("companies", "evaluations_total")
    op.drop_column("companies", "evaluations_used")
    op.drop_column("companies", "evaluation_limit")
    op.drop_column("companies", "period_started_at")
    op.drop_column("companies", "trial_ends_at")
    op.drop_column("companies", "trial_started_at")
    op.drop_column("companies", "plan_changed_at")
    op.drop_column("companies", "plan")
