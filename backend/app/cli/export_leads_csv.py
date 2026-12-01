import argparse
import asyncio
from collections.abc import Sequence
import io
import sys
from typing import Optional

from app.core.database import async_session
from app.services.ops_export_service import (
    LEADS_CSV_HEADERS,
    build_leads_csv_rows,
    write_csv,
)
from app.services.ops_output import (
    BucketOutputError,
    require_cloud_storage,
    write_ops_text_to_bucket,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.export_leads_csv",
        description="Export trial leads to CSV.",
    )
    parser.add_argument(
        "--to-bucket",
        action="store_true",
        help="Write the CSV to the private storage bucket instead of stdout.",
    )
    return parser


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = _build_parser()
    raw_args = [] if argv is None else list(argv)
    return parser.parse_args(raw_args)


async def export_leads(*, to_bucket: bool = False) -> int:
    if to_bucket:
        require_cloud_storage()

    async with async_session() as session:
        rows = await build_leads_csv_rows(session)

    if to_bucket:
        buf = io.StringIO()
        write_csv(buf, LEADS_CSV_HEADERS, rows)
        try:
            written = await write_ops_text_to_bucket(
                "export-leads",
                buf.getvalue(),
                extension="csv",
            )
        except BucketOutputError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except Exception as exc:
            print(f"Bucket upload failed ({type(exc).__name__}).", file=sys.stderr)
            return 2
        print(f"Wrote {len(rows)} rows to gs://{written.bucket_name}/{written.object_name}")
        return 0

    write_csv(sys.stdout, LEADS_CSV_HEADERS, rows)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = _parse_args(argv)
    try:
        code = asyncio.run(export_leads(to_bucket=args.to_bucket))
    except BucketOutputError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main(sys.argv[1:])
