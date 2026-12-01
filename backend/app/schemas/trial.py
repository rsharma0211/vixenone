import re
import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, field_validator

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_REGEX = re.compile(r"^[0-9+\-() ]+$")


def format_reference(reference_number: int) -> str:
    return f"VXT-{reference_number:06d}"


class TrialEnquiryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str
    company_name: str
    email: str
    phone: str
    designation: str
    country: Literal["india", "uae", "other"]
    evaluation_area: Literal["housekeeping", "maintenance", "security", "other_procurement"]
    consent: bool
    website: Optional[str] = None

    @field_validator(
        "full_name",
        "company_name",
        "email",
        "phone",
        "designation",
        "country",
        "evaluation_area",
        "website",
        mode="before",
    )
    @classmethod
    def trim_text(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        if len(v) < 2 or len(v) > 100:
            raise ValueError("Full name must be between 2 and 100 characters.")
        return v

    @field_validator("company_name")
    @classmethod
    def validate_company_name(cls, v: str) -> str:
        if len(v) < 2 or len(v) > 150:
            raise ValueError("Company name must be between 2 and 150 characters.")
        return v

    @field_validator("designation")
    @classmethod
    def validate_designation(cls, v: str) -> str:
        if len(v) < 2 or len(v) > 100:
            raise ValueError("Designation must be between 2 and 100 characters.")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        lowered = v.lower()
        if not lowered or len(lowered) > 254 or not EMAIL_REGEX.match(lowered):
            raise ValueError("Please enter a valid email address.")
        return lowered

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        if len(v) < 7 or len(v) > 20 or not PHONE_REGEX.match(v):
            raise ValueError(
                "Phone number must be 7 to 20 characters using digits, spaces, +, -, (, or )."
            )
        return v

    @field_validator("consent")
    @classmethod
    def validate_consent(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("Consent must be accepted.")
        return v


class TrialEnquiryResponse(BaseModel):
    lead_id: uuid.UUID
    reference: str
