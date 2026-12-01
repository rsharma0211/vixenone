import math
from datetime import datetime, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status

from app.core import clock
from app.core.config import settings
from app.models.company import Company
from app.schemas.user import UserPlanResponse

IST = ZoneInfo("Asia/Kolkata")
PlanAction = Literal["create", "extraction", "analysis"]


class PlanBlockedError(HTTPException):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": code, "message": message},
        )


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_ist_date(dt: datetime) -> str:
    ist_dt = _ensure_utc(dt).astimezone(IST)
    return f"{ist_dt.day} {ist_dt.strftime('%b %Y')}"


def current_utc_month_start(now_utc: datetime) -> datetime:
    now_utc = _ensure_utc(now_utc)
    return datetime(now_utc.year, now_utc.month, 1, tzinfo=timezone.utc)


def next_utc_month_start(now_utc: datetime) -> datetime:
    now_utc = _ensure_utc(now_utc)
    if now_utc.month == 12:
        return datetime(now_utc.year + 1, 1, 1, tzinfo=timezone.utc)
    return datetime(now_utc.year, now_utc.month + 1, 1, tzinfo=timezone.utc)


def check_company_plan(
    company: Company,
    action: PlanAction,
    now: Optional[datetime] = None,
) -> None:
    """Enforce account plan rules in order. Raises PlanBlockedError (HTTP 403) when blocked."""
    now_utc = _ensure_utc(now if now is not None else clock.get_utc_now())
    support_email = settings.SUPPORT_EMAIL

    # a. internal: allow
    if company.plan == "internal":
        return

    # b. ended: block with code plan_ended
    if company.plan == "ended":
        raise PlanBlockedError(
            code="plan_ended",
            message=(
                f"Your plan has ended. You can still view and print your evaluations. "
                f"To continue, email {support_email}."
            ),
        )

    # c. trial and now is at or after trial_ends_at: block with code trial_expired (all three actions)
    if company.plan == "trial":
        if company.trial_ends_at is not None:
            trial_end_utc = _ensure_utc(company.trial_ends_at)
            if now_utc >= trial_end_utc:
                trial_end_date = format_ist_date(trial_end_utc)
                raise PlanBlockedError(
                    code="trial_expired",
                    message=(
                        f"Your free trial ended on {trial_end_date}. "
                        f"You can still view and print your evaluations. "
                        f"To continue, email {support_email}."
                    ),
                )

        # d. create only, trial: if evaluations_used >= evaluation_limit -> trial_evaluation_limit
        if action == "create" and company.evaluation_limit is not None:
            if company.evaluations_used >= company.evaluation_limit:
                raise PlanBlockedError(
                    code="trial_evaluation_limit",
                    message=(
                        f"Your free trial includes {company.evaluation_limit} evaluations, "
                        f"and you have used all of them. To continue, email {support_email}."
                    ),
                )
        return

    # e. create only, paid: monthly reset and limit check
    if company.plan == "paid":
        if action == "create":
            month_start = current_utc_month_start(now_utc)
            if company.period_started_at is None or _ensure_utc(company.period_started_at) < month_start:
                company.evaluations_used = 0
                company.period_started_at = month_start

            if company.evaluation_limit is not None and company.evaluations_used >= company.evaluation_limit:
                reset_date = format_ist_date(next_utc_month_start(now_utc))
                raise PlanBlockedError(
                    code="plan_evaluation_limit",
                    message=(
                        f"Your plan includes {company.evaluation_limit} evaluations each month, "
                        f"and you have used all of them. The count resets on {reset_date}. "
                        f"To add more, email {support_email}."
                    ),
                )
        # f. Extraction and analysis are not limited for paid.
        return


def build_user_plan_response(
    company: Company,
    now: Optional[datetime] = None,
) -> UserPlanResponse:
    """Build read-only plan summary for /api/me without mutating the company row."""
    now_utc = _ensure_utc(now if now is not None else clock.get_utc_now())

    trial_ends_at: Optional[datetime] = None
    days_left: Optional[int] = None
    limit_resets_at: Optional[datetime] = None
    evaluations_used = company.evaluations_used

    if company.plan == "trial" and company.trial_ends_at is not None:
        trial_ends_at = _ensure_utc(company.trial_ends_at)
        remaining_seconds = (trial_ends_at - now_utc).total_seconds()
        days_left = 0 if remaining_seconds <= 0 else math.ceil(remaining_seconds / 86400)
    elif company.plan == "paid":
        month_start = current_utc_month_start(now_utc)
        if company.period_started_at is None or _ensure_utc(company.period_started_at) < month_start:
            evaluations_used = 0
        limit_resets_at = next_utc_month_start(now_utc)

    return UserPlanResponse(
        plan=company.plan,  # type: ignore[arg-type]
        trial_ends_at=trial_ends_at,
        days_left=days_left,
        evaluations_used=evaluations_used,
        evaluation_limit=company.evaluation_limit,
        limit_resets_at=limit_resets_at,
    )
