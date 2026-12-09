from typing import Any, Literal, TypedDict
from pydantic import BaseModel, ConfigDict, Field

CURRENT_SCHEMA_VERSION = 2

class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")

class InvestigationState(TypedDict, total=False):
    schema_version: int
    investigation_id: str
    payment_id: str
    payment_data: dict
    payment_status: dict
    account_data: dict
    transaction_history: list
    risk_signals: list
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
    id: str
    label: str
    value: str
    source: str
    timestamp: str

class InvestigationOutput(Contract):
    kind: Literal["investigation_facts"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    headline: str
    payment_data: dict[str, Any]
    payment_status: dict[str, Any]
    account_data: dict[str, Any]
    transaction_history: list[dict[str, Any]] = Field(default_factory=list)
    risk_signals: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)

class IntelligenceOutput(Contract):
    kind: Literal["return_code_reference"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    headline: str
    lookup_type: Literal["ACH_RETURN_CODE_REFERENCE"]
    code: str
    definition: str
    standard_handling: str
    retry_candidate: bool

Cause = Literal["INSUFFICIENT_FUNDS", "INVALID_ACCOUNT_INFO", "ACCOUNT_CLOSED",
                "PROCESSING_ERROR", "DUPLICATE_PAYMENT", "ACCOUNT_RESTRICTION",
                "AUTHORIZATION_ISSUE", "UNKNOWN"]
Action = Literal["CUSTOMER_NOTIFICATION", "REQUEST_ACCOUNT_CORRECTION", "RETRY_PAYMENT",
                 "MARK_NON_RETRYABLE", "ESCALATE", "REQUEST_MORE_INVESTIGATION"]

class PolicyReason(Contract):
    code: str
    message: str

class PolicyCheckItem(Contract):
    code: str
    passed: bool
    reason_code: str | None = None

class PolicyHandlingRule(Contract):
    code: str
    rule_text: str
    action: Action

class PolicyCheck(Contract):
    allowed: bool
    retry_allowed: bool
    checks: list[PolicyCheckItem] = Field(default_factory=list)
    reasons: list[PolicyReason] = Field(default_factory=list)
    rules_checked: list[str] = Field(default_factory=list)
    handling_rule: PolicyHandlingRule | None = None
    informational_notes: list[str] = Field(default_factory=list)

class RiskOutput(Contract):
    kind: Literal["risk_policy"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    headline: str
    signal_evidence_ids: list[str] = Field(default_factory=list)
    policy_check: PolicyCheck
    permitted_action: Action

class RuledOutCause(Contract):
    cause: str
    reason: str

class RootCauseOutput(Contract):
    kind: Literal["root_cause_diagnosis"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    classification: Cause
    confidence: float = Field(ge=0, le=1)
    diagnosis: str
    deciding_evidence: list[str] = Field(default_factory=list)
    ruled_out: list[RuledOutCause] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)

class ActionStep(Contract):
    number: int
    owner: str
    task: str

class ResolutionOutput(Contract):
    kind: Literal["resolution_action_plan"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    headline: str
    action: Action
    next_steps: list[ActionStep] = Field(default_factory=list)
    if_approved: str
    if_rejected: str
    recommendation_changes: list[str] = Field(default_factory=list)

class AuditStep(Contract):
    order: int
    actor: str
    action: str
    state: str

class AuditOutput(Contract):
    kind: Literal["audit_record"]
    schema_version: int = CURRENT_SCHEMA_VERSION
    headline: str
    chronology: list[AuditStep] = Field(default_factory=list)
    current_state: str
    execution_status: Literal["NOT_EXECUTED", "SIMULATED_EXECUTION"]

class OrchestratorOutput(Contract):
    kind: Literal["orchestrator_status"]
    schema_version: int = CURRENT_SCHEMA_VERSION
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
