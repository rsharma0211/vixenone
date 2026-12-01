import argparse
import asyncio
from collections.abc import Sequence
import sys
from typing import Optional
import uuid

from app.core.database import async_session
from app.services.set_admin_service import (
    SetAdminAction,
    SetAdminError,
    SetAdminResult,
    set_admin,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.set_admin",
        description="Grant or revoke admin access for a user (dry run unless --apply).",
    )
    target_group = parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--email", default=None, help="User email address.")
    target_group.add_argument("--account-id", default=None, help="Company account UUID.")
    action_group = parser.add_mutually_exclusive_group(required=True)
    action_group.add_argument(
        "--grant",
        action="store_true",
        help="Grant admin access.",
    )
    action_group.add_argument(
        "--revoke",
        action="store_true",
        help="Revoke admin access.",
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

    return args


async def _run(args: argparse.Namespace) -> SetAdminResult:
    selected_action: SetAdminAction = "grant" if args.grant else "revoke"
    async with async_session() as session:
        return await set_admin(
            session,
            email=args.email,
            account_id=args.account_id_uuid,
            action=selected_action,
            apply=args.apply,
        )


def run_set_admin(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        return exc.code if isinstance(exc.code, int) else 2
    try:
        result = asyncio.run(_run(args))
    except SetAdminError as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2

    if not result.changed:
        print(
            f"user_id={result.user_id} "
            f"account_id={result.account_id} "
            f"action={result.action} "
            f"current_is_admin={str(result.previous_is_admin).lower()} "
            f"new_is_admin={str(result.new_is_admin).lower()} "
            f"status=no_change "
            f"no change"
        )
        return 0

    mode = "applied" if result.applied else "dry_run"
    print(
        f"user_id={result.user_id} "
        f"account_id={result.account_id} "
        f"action={result.action} "
        f"current_is_admin={str(result.previous_is_admin).lower()} "
        f"new_is_admin={str(result.new_is_admin).lower()} "
        f"status={mode} "
        f"mode={mode}"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> None:
    code = run_set_admin(argv)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
