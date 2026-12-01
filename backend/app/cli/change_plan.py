import argparse
import asyncio
from collections.abc import Sequence
from datetime import datetime
import sys
from typing import Optional
import uuid

from app.core.database import async_session
from app.services.ops_output import (
    BucketOutputError,
    require_cloud_storage,
    write_ops_text_to_bucket,
)
from app.services.plan_change_service import (
    AccountSnapshot,
    PlanChangeError,
    PlanChangeResult,
    end_paid,
    extend_trial,
    mark_internal,
    mark_paid,
)


def _format_dt(dt: Optional[datetime]) -> str:
    if dt is None:
        return "-"
    return dt.isoformat()


def _format_account(label: str, snap: AccountSnapshot) -> str:
    lines = [
        f"{label}:",
        f"  account ID: {snap.account_id}",
        f"  company name: {snap.company_name or '-'}",
        f"  plan: {snap.plan}",
        f"  trial end: {_format_dt(snap.trial_ends_at)}",
        f"  evaluation limit: {snap.evaluation_limit if snap.evaluation_limit is not None else '-'}",
        f"  used this period: {snap.evaluations_used}",
        f"  total: {snap.evaluations_total}",
    ]
    return "\n".join(lines)


def _format_report_lines(result: PlanChangeResult) -> list[str]:
    event_label = result.event_type or "-"
    if not result.applied:
        return [
            _format_account("Account", result.before),
            f"Dry run (no changes saved): action={result.action}, event={event_label}",
            _format_account("Planned after", result.after),
        ]
    return [
        _format_account("Before", result.before),
        _format_account("After", result.after),
        f"Applied action={result.action}, event={event_label}",
    ]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.change_plan",
        description="Inspect or change an account's plan.",
    )
    target_group = parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--email", default=None, help="User email address.")
    target_group.add_argument("--account-id", default=None, help="Company account UUID.")
    parser.add_argument(
        "--action",
        required=True,
        choices=("mark-paid", "extend-trial", "end-paid", "mark-internal"),
        help="Plan change action to perform.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Monthly evaluation limit (mark-paid only, >= 1).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Trial extension in days (extend-trial only, 1 to 90).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the change. Without this flag, runs as a dry run.",
    )
    parser.add_argument(
        "--to-bucket",
        action="store_true",
        help="Write the full report to the private storage bucket instead of stdout.",
    )
    return parser


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.email is not None and not args.email.strip():
        parser.error("--email must not be empty.")

    if args.account_id is not None:
        raw_id = args.account_id.strip()
        if not raw_id:
            parser.error("--account-id must not be empty.")
        try:
            args.account_id_uuid = uuid.UUID(raw_id)
        except ValueError:
            parser.error("--account-id must be a valid UUID.")
    else:
        args.account_id_uuid = None

    if args.action == "mark-paid":
        if args.limit is None:
            parser.error("--limit is required for --action mark-paid.")
        if args.limit < 1:
            parser.error("--limit must be at least 1.")
        if args.days is not None:
            parser.error("--days is only valid with --action extend-trial.")
    elif args.action == "extend-trial":
        if args.days is None:
            parser.error("--days is required for --action extend-trial.")
        if args.days < 1 or args.days > 90:
            parser.error("--days must be between 1 and 90.")
        if args.limit is not None:
            parser.error("--limit is only valid with --action mark-paid.")
    elif args.action == "end-paid":
        if args.limit is not None:
            parser.error("--limit is only valid with --action mark-paid.")
        if args.days is not None:
            parser.error("--days is only valid with --action extend-trial.")
    elif args.action == "mark-internal":
        if args.limit is not None:
            parser.error("--limit is only valid with --action mark-paid.")
        if args.days is not None:
            parser.error("--days is only valid with --action extend-trial.")

    return args


async def _run(args: argparse.Namespace) -> PlanChangeResult:
    async with async_session() as session:
        if args.action == "mark-paid":
            return await mark_paid(
                session,
                email=args.email,
                account_id=args.account_id_uuid,
                limit=args.limit,
                apply=args.apply,
            )
        if args.action == "extend-trial":
            return await extend_trial(
                session,
                email=args.email,
                account_id=args.account_id_uuid,
                days=args.days,
                apply=args.apply,
            )
        if args.action == "mark-internal":
            return await mark_internal(
                session,
                email=args.email,
                account_id=args.account_id_uuid,
                apply=args.apply,
            )
        return await end_paid(
            session,
            email=args.email,
            account_id=args.account_id_uuid,
            apply=args.apply,
        )


def run_change_plan(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    if args.to_bucket:
        try:
            require_cloud_storage()
        except BucketOutputError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    try:
        result = asyncio.run(_run(args))
    except PlanChangeError as exc:
        if args.to_bucket:
            reason = exc.safe_reason or str(exc)
            print(f"Refused: {reason}")
        else:
            print(f"Refused: {exc}")
        return 1

    report_lines = _format_report_lines(result)
    if args.to_bucket:
        mode_label = "applied" if result.applied else "dry run"
        print(
            f"account_id={result.before.account_id} "
            f"action={result.action} "
            f"mode={mode_label} "
            f"event={result.event_type or '-'}"
        )
        report_text = "\n".join(report_lines) + "\n"
        try:
            written = asyncio.run(
                write_ops_text_to_bucket("change-plan", report_text, extension="txt")
            )
        except Exception as exc:
            exc_name = type(exc).__name__
            if result.applied:
                print(
                    f"Report upload failed ({exc_name}). The change is applied. Do not run it again.",
                    file=sys.stderr,
                )
            else:
                print(
                    f"Report upload failed ({exc_name}). Dry run, nothing changed.",
                    file=sys.stderr,
                )
            return 3
        print(f"Report written to gs://{written.bucket_name}/{written.object_name}")
        return 0

    for line in report_lines:
        print(line)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> None:
    code = run_change_plan(argv)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
