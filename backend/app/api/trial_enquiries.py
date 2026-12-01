from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.trial import TrialEnquiryCreate, TrialEnquiryResponse
from app.services.trial_lead_service import TrialLeadService

router = APIRouter(prefix="/api/trial-enquiries", tags=["trial-enquiries"])


@router.post("", response_model=TrialEnquiryResponse)
async def create_trial_enquiry(
    payload: TrialEnquiryCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> TrialEnquiryResponse:
    return await TrialLeadService.submit_enquiry(db, request, payload, background_tasks)
