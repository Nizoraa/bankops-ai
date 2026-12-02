"""Application-owned persistence and failure handling around the pure agent graph."""
import asyncio
import logging
import time
from datetime import datetime
from .models import Session, Investigation, AgentRun, Resolution, Finding, uid, now
from .service import audit, transition, require, audit_view
from .policy import evaluate, permitted_action
from .tools import BankingTools
from .agents.orchestrator import build_graph, completion

logger = logging.getLogger("bankops")
case_limiter = asyncio.Semaphore(2)
demo_lifecycle_lock = asyncio.Lock()

def persist(iid, state):
    with Session.begin() as db:
        inv = require(db, Investigation, iid)
        inv.state = {**inv.state, **state}

async def execute_graph(app, initial):
    tools = BankingTools(app, initial["payment_id"])

    def instrument(agent_name, fn):
        async def node(state):
            rid, started = uid("RUN-"), time.monotonic()
            with Session.begin() as db:
                db.add(AgentRun(id=rid, investigation_id=state["investigation_id"],
                    agent_name=agent_name, status="RUNNING", input=dict(state),
                    summary="Reviewing synthetic evidence…"))
                audit(db, state["investigation_id"], "AGENT_STARTED", f"{agent_name} started", actor=agent_name)
            try:
                output = await fn(state, tools)
                data = output.model_dump()
                if agent_name == "Investigation Agent":
                    update = data
                    summary = f"Collected {len(data['evidence'])} source-referenced findings from mock banking APIs."
                elif agent_name == "Payment Intelligence Agent":
                    update = {"payment_intelligence": data}
                    summary = f"{data['code']} — {data['meaning']}. {data['handling']}"
                elif agent_name == "Risk & Policy Agent":
                    payment_status = await tools.get_payment_status()
                    check = evaluate(state["payment_data"], state["account_data"], data["signals"], payment_status)
                    data["policy_check"] = check.model_dump()
                    data["permitted_action"] = permitted_action(state["payment_data"], check)
                    update = {"risk_assessment": data}
                    summary = " ".join(check.reasons)
                    with Session.begin() as db:
                        audit(db, state["investigation_id"], "POLICY_DECISION", summary,
                              actor="deterministic policy engine", details=check.model_dump())
                elif agent_name == "Root Cause Agent":
                    update = {"root_cause": data}
                    summary = f"{data['classification']} · {data['confidence']:.0%} confidence. {data['explanation']}"
                    with Session.begin() as db:
                        db.add(Finding(id=uid("FND-"), investigation_id=state["investigation_id"], data=data))
                elif agent_name == "Resolution Agent":
                    update = {"resolution_recommendation": data}
                    summary = f"{data['action']}: {data['rationale']}"
                else:
                    update = {"audit_summary": data["summary"]}
                    summary = data["summary"]
                with Session.begin() as db:
                    run = require(db, AgentRun, rid)
                    run.status, run.output, run.summary = "COMPLETED", data, summary
                    run.duration_ms, run.completed_at = int((time.monotonic()-started)*1000), now()
                    audit(db, state["investigation_id"], "AGENT_COMPLETED", summary,
                          actor=agent_name, details={"agent_run_id": rid})
                    db.flush()
                    update["audit_events"] = audit_view(db, state["investigation_id"])
                    inv = require(db, Investigation, state["investigation_id"])
                    inv.state = {**inv.state, **update}
                return update
            except Exception:
                with Session.begin() as db:
                    run = require(db, AgentRun, rid)
                    run.status, run.summary = "FAILED", "Agent failed safely. No action was authorized or executed."
                    run.duration_ms, run.completed_at = int((time.monotonic()-started)*1000), now()
                    audit(db, state["investigation_id"], "AGENT_FAILED", run.summary, actor=agent_name)
                raise
        return node

    return await build_graph(instrument).ainvoke(initial)

async def run_investigation(app, iid):
    async with demo_lifecycle_lock, case_limiter:
        try:
            with Session() as db:
                inv = require(db, Investigation, iid)
                state = dict(inv.state)
            result = await execute_graph(app, state)
            rec = result["resolution_recommendation"]
            supervisor = completion(result)
            status = supervisor.current_status
            with Session.begin() as db:
                inv = require(db, Investigation, iid)
                inv.state = {**inv.state, **result, **supervisor.model_dump(),
                             "audit_summary": result.get("audit_summary")}
                db.add(Resolution(id=uid("RES-"), investigation_id=iid, action=rec["action"],
                    status="BLOCKED" if status == "ESCALATED" else "PENDING",
                    data={"rationale": rec["rationale"], "policy_check": result["risk_assessment"]["policy_check"]}))
                transition(db, inv, status)
                supervisor_run = db.query(AgentRun).filter_by(
                    investigation_id=iid, agent_name="Payment Orchestrator", status="RUNNING").first()
                if supervisor_run:
                    supervisor_run.status = "COMPLETED"
                    supervisor_run.output = supervisor.model_dump()
                    supervisor_run.completed_at = now()
                    supervisor_run.duration_ms = int((datetime.fromisoformat(now()) -
                        datetime.fromisoformat(supervisor_run.started_at)).total_seconds()*1000)
                    supervisor_run.summary = supervisor.summary
                    audit(db, iid, "AGENT_COMPLETED", supervisor.summary, actor="Payment Orchestrator")
        except Exception as exc:
            logger.error("Investigation failed: %s (%s)", iid, type(exc).__name__)
            with Session.begin() as db:
                inv = require(db, Investigation, iid)
                inv.state = {**inv.state, "error":"Investigation could not complete. No action was authorized. You may retry this failed investigation.",
                             "approval_status":"NOT_PERMITTED"}
                transition(db, inv, "FAILED")
                for run in db.query(AgentRun).filter_by(investigation_id=iid, status="RUNNING"):
                    run.status, run.completed_at, run.summary = "FAILED", now(), "Investigation stopped safely."
                audit(db, iid, "INVESTIGATION_FAILED", "Investigation stopped safely; no action executed.",
                      details={"error_type":type(exc).__name__})
