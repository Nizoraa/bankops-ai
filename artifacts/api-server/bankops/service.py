from sqlalchemy import select
from fastapi import HTTPException
from .models import Session, Payment, Account, Customer, Investigation, Resolution, AgentRun, AuditEvent, uid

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
    state = inv.state if inv else {}
    return {**p.data,"id":p.id,"account_id":p.account_id,"account_last4":account.last4,
        "customer_name":customer.name,"amount":float(p.amount),"status":p.status,
        "investigation_id":inv.id if inv else None,
        "ai_assessment":state.get("root_cause",{}).get("classification"),
        "confidence":state.get("root_cause",{}).get("confidence"),
        "recommended_action":state.get("resolution_recommendation",{}).get("action")}

def runs_view(db, iid):
    return [{k:getattr(r,k) for k in ["id","agent_name","status","started_at","completed_at","duration_ms","summary","output"]}
            for r in db.scalars(select(AgentRun).where(AgentRun.investigation_id==iid).order_by(AgentRun.started_at))]

def audit_view(db, iid):
    return [{k:getattr(e,k) for k in ["id","event_type","actor","message","created_at","details"]}
            for e in db.scalars(select(AuditEvent).where(AuditEvent.investigation_id==iid).order_by(AuditEvent.created_at,AuditEvent.id))]

def investigation_view(db, inv):
    s = inv.state
    runs = runs_view(db, inv.id)
    summary = s.get("audit_summary") or next(
        (r["output"].get("summary") for r in reversed(runs)
         if r["agent_name"] == "Audit Agent" and r["status"] == "COMPLETED"), None)
    result = {"id":inv.id,"payment_id":inv.payment_id,"status":inv.status,"created_at":inv.created_at,
        "approval_status":s.get("approval_status","PENDING"),"evidence":s.get("evidence",[]),
        "audit_summary":summary,"error":s.get("error"),
        "agent_runs":runs,"audit_events":audit_view(db,inv.id)}
    if s.get("root_cause"):
        result["root_cause"] = s["root_cause"]
    if s.get("execution_result"):
        result["execution_result"] = s["execution_result"]
    resolution = db.scalar(select(Resolution).where(Resolution.investigation_id==inv.id))
    if resolution:
        result["resolution"] = {**resolution.data,"id":resolution.id,"action":resolution.action,"status":resolution.status}
    return result
