from sqlalchemy import select
from fastapi import HTTPException
from .models import Session, Payment, Account, Customer, Investigation, Resolution, AgentRun, AuditEvent, uid
from .schemas import (
    CURRENT_SCHEMA_VERSION,
    AuditOutput,
    IntelligenceOutput,
    InvestigationOutput,
    OrchestratorOutput,
    ResolutionOutput,
    RiskOutput,
    RootCauseOutput,
)
from pydantic import ValidationError

LEGACY_FORMAT_NOTICE = (
    "Created with an older agent version — reset or re-run to see the new format."
)
AGENT_OUTPUT_MODELS = {
    "orchestrator_status": OrchestratorOutput,
    "investigation_facts": InvestigationOutput,
    "return_code_reference": IntelligenceOutput,
    "risk_policy": RiskOutput,
    "root_cause_diagnosis": RootCauseOutput,
    "resolution_action_plan": ResolutionOutput,
    "audit_record": AuditOutput,
}
AGENT_NAME_KINDS = {
    "Payment Orchestrator": "orchestrator_status",
    "Investigation Agent": "investigation_facts",
    "Payment Intelligence Agent": "return_code_reference",
    "Risk & Policy Agent": "risk_policy",
    "Root Cause Agent": "root_cause_diagnosis",
    "Resolution Agent": "resolution_action_plan",
    "Audit Agent": "audit_record",
}


def _array(value):
    return value if isinstance(value, list) else []


def _object_array(value):
    return [
        item for item in _array(value)
        if isinstance(item, dict)
    ]


def _string_array(value):
    return [
        item for item in _array(value)
        if isinstance(item, str)
    ]


def _normalize_evidence(value):
    evidence = []
    for index, item in enumerate(_object_array(value), start=1):
        normalized = dict(item)
        if not isinstance(normalized.get("id"), str) or not normalized["id"]:
            normalized["id"] = f"EV-LEGACY-{index:03d}"
        evidence.append(normalized)
    return evidence


def normalize_agent_output(output, agent_name=None):
    if not isinstance(output, dict):
        return None
    candidate = dict(output)
    kind = candidate.get("kind")
    if not kind:
        kind = AGENT_NAME_KINDS.get(agent_name)
        if kind is None:
            return None
        candidate["kind"] = kind
    elif not isinstance(kind, str):
        return None
    model = AGENT_OUTPUT_MODELS.get(kind)
    if model is None:
        return None
    try:
        return model.model_validate(candidate).model_dump()
    except ValidationError:
        return None


def _normalize_root_cause(root_cause, schema_version):
    if not isinstance(root_cause, dict):
        return None
    normalized = normalize_agent_output(root_cause, "Root Cause Agent")
    if normalized:
        return normalized
    return {
        "kind": "root_cause_diagnosis",
        "schema_version": schema_version,
        "classification": root_cause.get("classification") or "UNKNOWN",
        "confidence": root_cause.get("confidence") or 0,
        "diagnosis": root_cause.get("diagnosis") or root_cause.get("explanation") or "",
        "deciding_evidence": _string_array(root_cause.get("deciding_evidence")),
        "ruled_out": _object_array(root_cause.get("ruled_out")),
        "open_questions": _string_array(root_cause.get("open_questions")),
    }


def _normalize_action_plan(plan, resolution, schema_version):
    normalized = normalize_agent_output(plan, "Resolution Agent")
    if normalized:
        return normalized
    if not isinstance(plan, dict):
        data = resolution.data if isinstance(resolution.data, dict) else {}
        return {
            "kind": "resolution_action_plan",
            "schema_version": schema_version,
            "headline": (
                data.get("rationale")
                or "This recommendation was created with an older agent version."
            ),
            "action": resolution.action,
            "next_steps": [],
            "if_approved": "",
            "if_rejected": "",
            "recommendation_changes": [],
        }
    data = resolution.data if isinstance(resolution.data, dict) else {}
    return {
        "kind": "resolution_action_plan",
        "schema_version": schema_version,
        "headline": data.get("rationale") or "This recommendation was created with an older agent version.",
        "action": resolution.action,
        "next_steps": [],
        "if_approved": "",
        "if_rejected": "",
        "recommendation_changes": [],
    }

def require(db, model, key):
    row = db.get(model, key)
    if row is None:
        raise HTTPException(404, f"{model.__name__} not found")
    return row

def audit(db, iid, event_type, message, actor="application", details=None):
    db.add(AuditEvent(id=uid("EVT-"),investigation_id=iid,event_type=event_type,
                      actor=actor,message=message,details=details or {}))

def transition(db, inv, status):
    old = inv.status
    inv.status = status
    require(db, Payment, inv.payment_id).status = status
    inv.state = {**inv.state,"current_status":status}
    audit(db,inv.id,"STATE_CHANGED",f"{old} → {status}",details={"from":old,"to":status})

def payment_view(db, p):
    account = require(db,Account,p.account_id)
    customer = require(db,Customer,account.customer_id)
    inv = db.scalar(select(Investigation).where(Investigation.payment_id==p.id))
    state = inv.state if inv and isinstance(inv.state, dict) else {}
    root_cause = state.get("root_cause")
    root_cause = root_cause if isinstance(root_cause, dict) else {}
    recommendation = state.get("resolution_recommendation")
    recommendation = recommendation if isinstance(recommendation, dict) else {}
    return {**p.data,"id":p.id,"account_id":p.account_id,"account_last4":account.last4,
        "customer_name":customer.name,"amount":float(p.amount),"status":p.status,
        "investigation_id":inv.id if inv else None,
        "ai_assessment":root_cause.get("classification"),
        "confidence":root_cause.get("confidence"),
        "recommended_action":recommendation.get("action")}

def runs_view(db, iid):
    result = []
    for run in db.scalars(
        select(AgentRun).where(AgentRun.investigation_id==iid).order_by(AgentRun.started_at)
    ):
        item = {
            key:getattr(run,key)
            for key in ["id","agent_name","status","started_at","completed_at","duration_ms","summary"]
        }
        if run.output:
            output = normalize_agent_output(run.output, run.agent_name)
            if output is None:
                item["legacy_output"] = True
            else:
                item["output"] = output
        result.append(item)
    return result

def audit_view(db, iid):
    return [{k:getattr(e,k) for k in ["id","event_type","actor","message","created_at","details"]}
            for e in db.scalars(select(AuditEvent).where(AuditEvent.investigation_id==iid).order_by(AuditEvent.created_at,AuditEvent.id))]

def investigation_view(db, inv):
    s = inv.state if isinstance(inv.state, dict) else {}
    runs = runs_view(db, inv.id)
    root_cause_data = s.get("root_cause")
    has_legacy_root = (
        root_cause_data is not None
        and normalize_agent_output(root_cause_data, "Root Cause Agent") is None
    )
    resolution = db.scalar(select(Resolution).where(Resolution.investigation_id==inv.id))
    resolution_data = resolution.data if resolution and isinstance(resolution.data, dict) else {}
    action_plan = resolution_data.get("action_plan")
    has_legacy_resolution = resolution is not None and (
        normalize_agent_output(action_plan, "Resolution Agent") is None
    )
    is_legacy = (
        has_legacy_root or has_legacy_resolution
    )
    response_schema_version = 1 if is_legacy else CURRENT_SCHEMA_VERSION
    summary = s.get("audit_summary") or next(
        (
            r.get("output", {}).get("headline") or r.get("output", {}).get("summary")
            for r in reversed(runs)
            if r["agent_name"] == "Audit Agent" and r["status"] == "COMPLETED"
        ),
        None,
    )
    result = {"id":inv.id,"payment_id":inv.payment_id,"status":inv.status,"created_at":inv.created_at,
        "schema_version":response_schema_version,
        "compatibility_notice":LEGACY_FORMAT_NOTICE if is_legacy else None,
        "approval_status":s.get("approval_status","PENDING"),
        "evidence":_normalize_evidence(s.get("evidence")),
        "audit_summary":summary,"error":s.get("error"),
        "agent_runs":runs,"audit_events":audit_view(db,inv.id)}
    root_cause = _normalize_root_cause(s.get("root_cause"), response_schema_version)
    if root_cause:
        result["root_cause"] = root_cause
    if s.get("execution_result"):
        result["execution_result"] = s["execution_result"]
    if resolution:
        result["resolution"] = {
            "action_plan": _normalize_action_plan(
                resolution_data.get("action_plan"), resolution, response_schema_version
            ),
            "analyst_rationale": resolution_data.get("analyst_rationale"),
            "analyst_comment": resolution_data.get("analyst_comment"),
            "approved_by": resolution_data.get("approved_by"),
            "id":resolution.id,
            "action":resolution.action,
            "status":resolution.status,
        }
    return result
