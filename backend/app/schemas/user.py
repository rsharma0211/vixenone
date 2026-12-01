from datetime import datetime
from enum import Enum
from typing import Literal, Optional
import uuid
from pydantic import BaseModel, ConfigDict, field_validator


class UserRole(str, Enum):
    FACILITIES_MANAGER = "facilities_manager"
    PROCUREMENT = "procurement"
    APPROVER = "approver"


class UserPlanResponse(BaseModel):
    plan: Literal["trial", "paid", "internal", "ended"]
    trial_ends_at: Optional[datetime] = None
    days_left: Optional[int] = None
    evaluations_used: int
    evaluation_limit: Optional[int] = None
    limit_resets_at: Optional[datetime] = None


class UserProfileResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: UserRole
    is_admin: bool = False
    plan: UserPlanResponse

    model_config = ConfigDict(from_attributes=True)


class UserProfileUpdate(BaseModel):
    display_name: Optional[str] = None
    role: Optional[UserRole] = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            stripped = v.strip()
            if not stripped:
                raise ValueError("Display name cannot be empty or whitespace")
            return stripped
        return v
