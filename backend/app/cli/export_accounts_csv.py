import asyncio
import sys

from app.core.database import async_session
from app.services.ops_export_service import (
    ACCOUNTS_CSV_HEADERS,
    build_accounts_csv_rows,
    write_csv,
)


async def export_accounts() -> None:
    async with async_session() as session:
        rows = await build_accounts_csv_rows(session)
    write_csv(sys.stdout, ACCOUNTS_CSV_HEADERS, rows)


def main() -> None:
    asyncio.run(export_accounts())


if __name__ == "__main__":
    main()
