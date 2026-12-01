import asyncio
import sys

from app.core.database import async_session
from app.services.ops_export_service import (
    LEADS_CSV_HEADERS,
    build_leads_csv_rows,
    write_csv,
)


async def export_leads() -> None:
    async with async_session() as session:
        rows = await build_leads_csv_rows(session)
    write_csv(sys.stdout, LEADS_CSV_HEADERS, rows)


def main() -> None:
    asyncio.run(export_leads())


if __name__ == "__main__":
    main()
