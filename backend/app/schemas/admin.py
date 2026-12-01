from datetime import datetime
from typing import List, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, model_validator

PlanLiteral = Literal["trial", "paid", "internal", "ended"]
AdminPlanAction = Literal["mark-paid", "extend-trial", "end-paid"]


class AdminAccountUser(BaseModel):
    user_id: uuid.UUID
    display_name: str
    email: str
    is_admin: bool


class AdminAccountItem(BaseModel):
    account_id: uuid.UUID
    company_name: Optional[str] = None
    user_emails: List[str]
    users: List[AdminAccountUser] = []
    plan: PlanLiteral
    created_at: datetime
    trial_ends_at: Optional[datetime] = None
    evaluations_used: int
    evaluation_limit: Optional[int] = None
    evaluations_total: int
    period_started_at: Optional[datetime] = None
    plan_changed_at: Optional[datetime] = None
    limit_resets_at: Optional[datetime] = None
    linked_lead_reference: Optional[str] = None
    linked_lead_company_name: Optional[str] = None


class AdminAccountsResponse(BaseModel):
    accounts: List[AdminAccountItem]


class AdminLeadItem(BaseModel):
    lead_id: uuid.UUID
    reference: str
    full_name: str
    company_name: str
    email: str
    phone: str
    designation: str
    country: str
    evaluation_area: str
    ip: Optional[str] = None
    repeat_of_reference: Optional[str] = None
    created_at: datetime
    email_status: str
    last_funnel_stage: Optional[str] = None
    linked_account_id: Optional[uuid.UUID] = None
    linked_account_plan: Optional[PlanLiteral] = None
    linked_account_evaluations_total: Optional[int] = None


class AdminLeadsResponse(BaseModel):
    leads: List[AdminLeadItem]


class AdminPlanSnapshot(BaseModel):
    account_id: uuid.UUID
    company_name: Optional[str] = None
    plan: PlanLiteral
    trial_ends_at: Optional[datetime] = None
    evaluation_limit: Optional[int] = None
    evaluations_used: int
    evaluations_total: int
    period_started_at: Optional[datetime] = None
    plan_changed_at: Optional[datetime] = None


class AdminPlanChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: AdminPlanAction
    limit: Optional[int] = None
    days: Optional[int] = None
    apply: bool

    @model_validator(mode="after")
    def validate_action_arguments(self) -> "AdminPlanChangeRequest":
        if self.action == "mark-paid":
            if self.days is not None:
                raise ValueError("days is only valid with extend-trial.")
            if self.limit is None or self.limit < 1:
                raise ValueError("limit must be at least 1 for mark-paid.")
        elif self.action == "extend-trial":
            if self.limit is not None:
                raise ValueError("limit is only valid with mark-paid.")
            if self.days is None or self.days < 1 or self.days > 90:
                raise ValueError("days must be between 1 and 90 for extend-trial.")
        elif self.action == "end-paid":
            if self.limit is not None or self.days is not None:
                raise ValueError("limit and days are not valid with end-paid.")
        return self


class AdminPlanChangeResponse(BaseModel):
    before: AdminPlanSnapshot
    after: AdminPlanSnapshot
    action: AdminPlanAction
    event_type: str
    applied: bool
