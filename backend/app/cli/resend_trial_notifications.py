import asyncio

from app.core.database import async_session
from app.repositories.trial_lead_repo import TrialLeadRepository
from app.services.trial_notification_service import send_lead_notification


async def resend_failed_notifications() -> tuple[int, int]:
    async with async_session() as session:
        failed_leads = await TrialLeadRepository.list_failed_notifications(session)
        lead_ids = [lead.id for lead in failed_leads]

    sent = 0
    still_failed = 0
    for lead_id in lead_ids:
        ok = await send_lead_notification(lead_id)
        if ok:
            sent += 1
        else:
            still_failed += 1
    return sent, still_failed


def main() -> None:
    sent, still_failed = asyncio.run(resend_failed_notifications())
    print(f"Resend failed notifications complete: sent={sent}, still_failed={still_failed}")


if __name__ == "__main__":
    main()
