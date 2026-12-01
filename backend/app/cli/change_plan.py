import argparse
import asyncio
from collections.abc import Sequence
from datetime import datetime
import sys
from typing import Optional

from app.core.database import async_session
from app.services.plan_change_service import (
    AccountSnapshot,
    PlanChangeError,
    PlanChangeResult,
    end_paid,
    extend_trial,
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


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.change_plan",
        description="Inspect or change an account's plan.",
    )
    parser.add_argument("--email", required=True, help="User email address.")
    parser.add_argument(
        "--action",
        required=True,
        choices=("mark-paid", "extend-trial", "end-paid"),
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
    return parser


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.email.strip():
        parser.error("--email must not be empty.")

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

    return args


async def _run(args: argparse.Namespace) -> PlanChangeResult:
    async with async_session() as session:
        if args.action == "mark-paid":
            return await mark_paid(
                session,
                email=args.email,
                limit=args.limit,
                apply=args.apply,
            )
        if args.action == "extend-trial":
            return await extend_trial(
                session,
                email=args.email,
                days=args.days,
                apply=args.apply,
            )
        return await end_paid(
            session,
            email=args.email,
            apply=args.apply,
        )


def run_change_plan(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    try:
        result = asyncio.run(_run(args))
    except PlanChangeError as exc:
        print(f"Refused: {exc}")
        return 1

    if not result.applied:
        print(_format_account("Account", result.before))
        print(
            f"Dry run (no changes saved): action={result.action}, event={result.event_type}"
        )
        print(_format_account("Planned after", result.after))
    else:
        print(_format_account("Before", result.before))
        print(_format_account("After", result.after))
        print(f"Applied action={result.action}, event={result.event_type}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> None:
    code = run_change_plan(argv)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
