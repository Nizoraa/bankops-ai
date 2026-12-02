from typing import Any, Literal, TypedDict
from pydantic import BaseModel, ConfigDict, Field

class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")

class InvestigationState(TypedDict, total=False):
    investigation_id: str
    payment_id: str
    payment_data: dict
    account_data: dict
    transaction_history: list
    payment_intelligence: dict
    risk_assessment: dict
    root_cause: dict
    resolution_recommendation: dict
    approval_status: str
    execution_result: dict
    audit_events: list
    current_status: str
    evidence: list
    audit_summary: str

class Evidence(Contract):
    label: str
    value: str
    source: str
    timestamp: str

class InvestigationOutput(Contract):
    payment_data: dict[str, Any]
    account_data: dict[str, Any]
    transaction_history: list[dict[str, Any]]
    evidence: list[Evidence]

class IntelligenceOutput(Contract):
    code: str
    meaning: str
    handling: str
    retry_candidate: bool

class RiskOutput(Contract):
    signals: list[dict[str, Any]]
    assessment: str
    escalation_recommended: bool

class PolicyCheck(Contract):
    allowed: bool
    retry_allowed: bool
    reasons: list[str]
    rules_checked: list[str]

Cause = Literal["INSUFFICIENT_FUNDS", "INVALID_ACCOUNT_INFO", "ACCOUNT_CLOSED",
                "PROCESSING_ERROR", "DUPLICATE_PAYMENT", "ACCOUNT_RESTRICTION",
                "AUTHORIZATION_ISSUE", "UNKNOWN"]
Action = Literal["CUSTOMER_NOTIFICATION", "REQUEST_ACCOUNT_CORRECTION", "RETRY_PAYMENT",
                 "MARK_NON_RETRYABLE", "ESCALATE", "REQUEST_MORE_INVESTIGATION"]

class RootCauseOutput(Contract):
    classification: Cause
    confidence: float = Field(ge=0, le=1)
    explanation: str
    supporting_evidence: list[str]
    alternative_causes: list[str]
    requires_human_review: bool

class ResolutionOutput(Contract):
    action: Action
    rationale: str

class AuditOutput(Contract):
    summary: str

class OrchestratorOutput(Contract):
    current_status: str
    approval_status: str
    summary: str

class InvestigationInput(Contract):
    payment_id: str

class ApprovalInput(Contract):
    approved: bool
    comment: str = Field(max_length=2000)

class ExecutionInput(Contract):
    idempotency_key: str = Field(min_length=8, max_length=200)

class DemoResetInput(Contract):
    confirm: Literal[True]

class DemoResetResult(Contract):
    reset: bool
    payments_reset: int
    cases_removed: int
    message: str

class RecommendationInput(Contract):
    action: Action
    rationale: str = Field(min_length=1, max_length=4000)
