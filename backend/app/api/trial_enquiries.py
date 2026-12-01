from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.database import get_db
from app.schemas.trial import TrialEnquiryCreate, TrialEnquiryResponse
from app.services.trial_lead_service import TrialLeadService
from app.services.user_service import UserService

router = APIRouter(prefix="/api/trial-enquiries", tags=["trial-enquiries"])


@router.post("", response_model=TrialEnquiryResponse)
async def create_trial_enquiry(
    payload: TrialEnquiryCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> TrialEnquiryResponse:
    return await TrialLeadService.submit_enquiry(db, request, payload, background_tasks)


@router.post("/{lead_id}/claim", status_code=status.HTTP_204_NO_CONTENT)
async def claim_trial_enquiry(
    lead_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    user = await UserService.get_or_create_profile(db, current_user)
    await TrialLeadService.claim_lead(db, user, lead_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
