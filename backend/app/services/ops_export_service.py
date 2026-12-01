import csv
from datetime import datetime
from typing import List, Optional, TextIO

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.admin_read_service import (
    FUNNEL_STAGE_ORDER,
    list_accounts,
    list_leads,
)
from app.services.plan_service import _ensure_utc

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@")

__all__ = [
    "ACCOUNTS_CSV_HEADERS",
    "FUNNEL_STAGE_ORDER",
    "LEADS_CSV_HEADERS",
    "build_accounts_csv_rows",
    "build_leads_csv_rows",
    "sanitize_csv_text",
    "write_csv",
]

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
    "linked_lead_company_name",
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
    records = await list_leads(session, newest_first=False)
    rows: List[List[str]] = []
    for record in records:
        rows.append(
            [
                record.reference,
                sanitize_csv_text(record.full_name),
                sanitize_csv_text(record.company_name),
                sanitize_csv_text(record.email),
                record.phone,
                sanitize_csv_text(record.designation),
                record.country,
                record.evaluation_area,
                record.ip or "",
                record.repeat_of_reference or "",
                _format_utc_iso(record.created_at),
                record.email_status,
                record.last_funnel_stage or "",
                str(record.linked_account_id) if record.linked_account_id is not None else "",
                record.linked_account_plan or "",
                (
                    str(record.linked_account_evaluations_total)
                    if record.linked_account_evaluations_total is not None
                    else ""
                ),
            ]
        )
    return rows


async def build_accounts_csv_rows(session: AsyncSession) -> List[List[str]]:
    records = await list_accounts(session, newest_first=False)
    rows: List[List[str]] = []
    for record in records:
        joined_emails = "; ".join(record.user_emails)
        rows.append(
            [
                str(record.account_id),
                sanitize_csv_text(record.company_name),
                sanitize_csv_text(joined_emails),
                record.plan,
                _format_utc_iso(record.created_at),
                _format_utc_iso(record.trial_ends_at),
                str(record.evaluations_used),
                str(record.evaluation_limit) if record.evaluation_limit is not None else "",
                str(record.evaluations_total),
                _format_utc_iso(record.plan_changed_at),
                sanitize_csv_text(record.linked_lead_company_name),
            ]
        )
    return rows


def write_csv(output: TextIO, headers: List[str], rows: List[List[str]]) -> None:
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
