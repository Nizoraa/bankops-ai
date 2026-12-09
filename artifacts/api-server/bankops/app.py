import os
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from fastapi import FastAPI, APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select, func, delete, update
from .models import (Session, Customer, Account, Payment, Transaction, RiskSignal,
                     Investigation, AgentRun, Finding, Resolution, Approval, AuditEvent, uid, now)
from .schemas import (
    CURRENT_SCHEMA_VERSION, InvestigationInput, ApprovalInput, ExecutionInput,
    RecommendationInput, DemoResetInput, DemoResetResult,
)
from .seed import seed, PAYMENT_ROWS, payment_seed_data
from .service import require, audit, transition, payment_view, investigation_view, audit_view, runs_view
from .policy import evaluate, permitted_action
from . import demo_limits, runtime

ANALYST = "Morgan Chen"

@asynccontextmanager
async def lifespan(app):
    # Schema is prepared explicitly in development; never perform startup DDL in production.
    seed()
    with Session.begin() as db:
        for inv in db.scalars(select(Investigation).where(Investigation.status=="INVESTIGATING")):
            inv.state={**inv.state,"error":"Server restarted during investigation. Retry safely; no action executed.","approval_status":"NOT_PERMITTED"}
            transition(db,inv,"FAILED")
            for run in db.scalars(select(AgentRun).where(AgentRun.investigation_id==inv.id,AgentRun.status=="RUNNING")):
                run.status,run.completed_at,run.summary="FAILED",now(),"Interrupted by server restart."
            audit(db,inv.id,"RECOVERY","Interrupted investigation failed closed after restart.")
    yield

app = FastAPI(title="BankOps AI — Synthetic Banking API",version="1.0.0",
              description="DEMO ENVIRONMENT. Synthetic data only. No real banking connections or money movement.",
              docs_url="/docs",lifespan=lifespan)
api = APIRouter(prefix="/api/v1")

@contextmanager
def guarded_write():
    try:
        with runtime.guarded_transaction(Session) as db:
            yield db
    except runtime.DemoResetInProgress:
        raise HTTPException(409,"Demo reset is in progress; retry this operation when it completes")

@app.middleware("http")
async def demo_headers(request: Request, call_next):
    response=await call_next(request)
    response.headers["X-BankOps-Environment"]="synthetic-demo"
    response.headers["Cache-Control"]="no-store"
    return response

def rate_limit_error(error: demo_limits.DemoLimitReached) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=error.message,
        headers={"Retry-After": str(error.retry_after_seconds)},
    )

@app.get("/api/healthz")
def health():
    return {"status":"ok"}

@api.get("/dashboard")
def dashboard(request: Request):
    with Session() as db:
        counts={k:0 for k in ["OPEN","INVESTIGATING","AWAITING_APPROVAL","APPROVED","ESCALATED","RESOLVED","REJECTED","FAILED"]}
        counts.update(dict(db.execute(select(Payment.status,func.count()).group_by(Payment.status)).all()))
        return {"counts":counts,"total_amount":float(db.scalar(select(func.sum(Payment.amount))) or 0),
                "total_exceptions":sum(counts.values()),"ai_enabled":bool(os.getenv("AI_INTEGRATIONS_OPENAI_BASE_URL")),
                "batch_cooldown_remaining_seconds":demo_limits.batch_cooldown_remaining_seconds(demo_limits.visitor_ip(request)),
                "analyst":ANALYST,"scenarios":[
                    {"payment_id":"PAY-10482","title":"Insufficient available funds","description":"$2,500 debit · $1,800 available · $2,500 hold. Notify, never auto-retry."},
                    {"payment_id":"PAY-10491","title":"Risk restriction","description":"$8,200 credit · account restriction. Remediation blocked; risk escalation."},
                    {"payment_id":"PAY-10503","title":"Safe processor retry","description":"Verified timeout · not settled · unique reference. Approve, then simulate retry."}]}

@api.post("/demo/reset", response_model=DemoResetResult)
async def reset_demo(body: DemoResetInput, request: Request):
    visitor=demo_limits.visitor_ip(request)
    try:
        demo_limits.ensure_reset_available(visitor)
    except demo_limits.DemoLimitReached as exc:
        raise rate_limit_error(exc)
    # Bump the generation before cancelling work so even an uncooperative LLM
    # response cannot persist after this point.
    try:
        runtime.begin_reset()
    except runtime.DemoResetInProgress:
        raise HTTPException(409,"A demo reset is already in progress")
    try:
        await runtime.cancel_active_tasks()
        with runtime.database_write_lock:
            with Session.begin() as db:
                payments=list(db.scalars(select(Payment).order_by(Payment.id).with_for_update()))
                investigations=list(db.scalars(select(Investigation).order_by(Investigation.id).with_for_update()))
                inv_ids=[inv.id for inv in investigations]
                if inv_ids:
                    # Explicit demo reset is the sole supported deletion path for audit history.
                    db.execute(delete(AuditEvent).where(AuditEvent.investigation_id.in_(inv_ids)))
                    db.execute(delete(Approval).where(Approval.resolution_id.in_(
                        select(Resolution.id).where(Resolution.investigation_id.in_(inv_ids)))))
                    db.execute(delete(Resolution).where(Resolution.investigation_id.in_(inv_ids)))
                    db.execute(delete(Finding).where(Finding.investigation_id.in_(inv_ids)))
                    db.execute(delete(AgentRun).where(AgentRun.investigation_id.in_(inv_ids)))
                    db.execute(delete(Investigation).where(Investigation.id.in_(inv_ids)))
                by_id={row[0]:row for row in PAYMENT_ROWS}
                for p in payments:
                    p.status="OPEN"
                    row=by_id.get(p.id)
                    if row:
                        _, account_index, amount, _, code, _ = row
                        p.account_id=f"ACC-{2001+account_index}"
                        p.amount=amount
                        p.data=payment_seed_data(code,p.id)
                db.flush()
                result=DemoResetResult(reset=True,payments_reset=len(payments),cases_removed=len(investigations),
                    message="Synthetic demo data restored. All payments are OPEN; investigation history was cleared.")
        demo_limits.record_reset(visitor)
        return result
    finally:
        runtime.finish_reset()

@api.get("/payments")
def payments():
    with Session() as db:
        return [payment_view(db,p) for p in db.scalars(select(Payment).order_by(Payment.id))]

@api.get("/payments/{id}")
def payment(id: str):
    with Session() as db:
        return payment_view(db,require(db,Payment,id))

@api.get("/payments/{id}/status")
def payment_status(id: str):
    with Session() as db:
        p=require(db,Payment,id)
        return {"payment_id":id,"status":p.status,**{k:p.data[k] for k in ["settlement_status","verified","duplicate_reference","retry_count"]}}

def account_view(a):
    return {"id":a.id,"customer_id":a.customer_id,"last4":a.last4,"status":a.status,
            "ledger_balance":float(a.ledger_balance),"available_balance":float(a.available_balance),
            "pending_holds":float(a.pending_holds),"currency":"USD","synthetic":True}

@api.get("/accounts/{id}")
@api.get("/accounts/{id}/balance")
def account(id: str):
    with Session() as db:
        return account_view(require(db,Account,id))

@api.get("/accounts/{id}/customer")
def customer(id: str):
    with Session() as db:
        a=require(db,Account,id)
        c=require(db,Customer,a.customer_id)
        return {"id":c.id,"name":c.name,**c.profile}

@api.get("/accounts/{id}/transactions")
def transactions(id: str):
    with Session() as db:
        require(db,Account,id)
        return [{"id":t.id,**t.data} for t in db.scalars(select(Transaction).where(Transaction.account_id==id))]

@api.get("/accounts/{id}/risk-signals")
def risk_signals(id: str):
    with Session() as db:
        require(db,Account,id)
        return [{"id":r.id,**r.data} for r in db.scalars(select(RiskSignal).where(RiskSignal.account_id==id))]

def start_case(db, payment_id):
    # Serialize concurrent starts per payment; unique FK enforces one investigation per case.
    p=db.scalar(select(Payment).where(Payment.id==payment_id).with_for_update())
    if not p:
        raise HTTPException(404,"Payment not found")
    existing=db.scalar(select(Investigation).where(Investigation.payment_id==payment_id))
    if existing and existing.status!="FAILED":
        return existing,False
    if existing:
        inv=existing
        inv.state={"schema_version":CURRENT_SCHEMA_VERSION,"investigation_id":inv.id,"payment_id":payment_id,"approval_status":"PENDING","audit_events":[],"evidence":[]}
        audit(db,inv.id,"INVESTIGATION_RETRIED","Analyst restarted failed investigation.",actor=ANALYST)
    else:
        iid=uid("INV-")
        inv=Investigation(id=iid,payment_id=payment_id,status="OPEN",
            state={"schema_version":CURRENT_SCHEMA_VERSION,"investigation_id":iid,"payment_id":payment_id,"approval_status":"PENDING","audit_events":[],"evidence":[]})
        db.add(inv)
        db.flush()
        audit(db,iid,"INVESTIGATION_CREATED",f"Investigation created for {payment_id}. Synthetic data only.",actor=ANALYST)
    transition(db,inv,"INVESTIGATING")
    db.add(AgentRun(id=uid("RUN-"),investigation_id=inv.id,agent_name="Payment Orchestrator",
                   status="RUNNING",input={"payment_id":payment_id},summary="Coordinating specialist agents; no financial permissions."))
    audit(db,inv.id,"AGENT_STARTED","Payment Orchestrator started.",actor="Payment Orchestrator")
    db.flush()
    return inv,True

@api.post("/investigations")
async def start(body: InvestigationInput, request: Request):
    visitor=demo_limits.visitor_ip(request)
    try:
        with guarded_write() as db:
            inv,created=start_case(db,body.payment_id)
            if created:
                demo_limits.consume_investigation(visitor)
            result=investigation_view(db,inv)
    except demo_limits.DemoLimitReached as exc:
        raise rate_limit_error(exc)
    if created:
        runtime.schedule_investigation(app,inv.id)
    return result

@api.post("/investigations/batch")
async def start_all(request: Request):
    visitor=demo_limits.visitor_ip(request)
    try:
        demo_limits.ensure_batch_available(visitor)
    except demo_limits.DemoLimitReached as exc:
        raise rate_limit_error(exc)
    try:
        with guarded_write() as db:
            ids=list(db.scalars(select(Payment.id).where(Payment.status=="OPEN").order_by(Payment.id)))
            started=[]
            for pid in ids:
                inv,created=start_case(db,pid)
                if created:
                    started.append(inv.id)
            if started:
                demo_limits.consume_batch(visitor,len(started))
    except demo_limits.DemoLimitReached as exc:
        raise rate_limit_error(exc)
    if started:
        runtime.schedule_batch(app,started)
    return {"started":len(started)}

@api.get("/investigations/{id}")
def investigation(id: str):
    with Session() as db:
        return investigation_view(db,require(db,Investigation,id))

@api.get("/investigations/{id}/timeline")
def timeline(id: str):
    with Session() as db:
        require(db,Investigation,id)
        return runs_view(db,id)

@api.get("/investigations/{id}/audit")
def events(id: str):
    with Session() as db:
        require(db,Investigation,id)
        return audit_view(db,id)

def fresh_policy(db, inv):
    p=require(db,Payment,inv.payment_id)
    a=require(db,Account,p.account_id)
    signals=[r.data for r in db.scalars(select(RiskSignal).where(RiskSignal.account_id==a.id))]
    pv=payment_view(db,p)
    return pv,evaluate(pv,account_view(a),signals,p.data)

@api.post("/investigations/{id}/recommendations")
def recommendations(id: str, body: RecommendationInput):
    # Public callers may not inject an uninvestigated action or modify approved recommendations.
    with guarded_write() as db:
        inv=db.scalar(select(Investigation).where(Investigation.id==id).with_for_update())
        if not inv:
            raise HTTPException(404,"Investigation not found")
        r=db.scalar(select(Resolution).where(Resolution.investigation_id==id).with_for_update())
        if inv.status!="AWAITING_APPROVAL" or not r or r.status!="PENDING":
            raise HTTPException(409,"A completed, pending investigation is required")
        p,check=fresh_policy(db,inv)
        if not check.allowed or body.action!=permitted_action(p,check):
            raise HTTPException(403,"Deterministic policy prohibits this recommendation")
        r.action=body.action
        plan = r.data.get("action_plan", {})
        r.data={
            **r.data,
            "action_plan":{
                **plan,
                "action":body.action,
                "headline":f"Analyst requested {body.action}; awaiting approval.",
            },
            "analyst_rationale":body.rationale,
        }
        audit(
            db,id,"POLICY_DECISION","Fresh recommendation policy check recorded.",
            actor="deterministic policy engine",details=check.model_dump(),
        )
        audit(db,id,"RECOMMENDATION_REVIEWED",body.rationale,actor=ANALYST,details={"action":body.action})
        db.flush()
        return investigation_view(db,inv)

@api.post("/resolutions/{id}/approve")
def approve(id: str, body: ApprovalInput):
    with guarded_write() as db:
        r=db.scalar(select(Resolution).where(Resolution.id==id).with_for_update())
        if not r:
            raise HTTPException(404,"Resolution not found")
        inv=require(db,Investigation,r.investigation_id)
        if inv.status!="AWAITING_APPROVAL" or r.status!="PENDING":
            raise HTTPException(409,"Only a pending recommendation can be approved or rejected")
        p,check=fresh_policy(db,inv)
        if body.approved and (not check.allowed or r.action!=permitted_action(p,check)):
            raise HTTPException(403,"Policy blocks approval; no override permitted")
        status="APPROVED" if body.approved else "REJECTED"
        db.add(Approval(id=uid("APR-"),resolution_id=id,
               data={"approved":body.approved,"comment":body.comment,"analyst":ANALYST,"created_at":now()}))
        r.status=status
        r.data={**r.data,"approved_by":ANALYST if body.approved else None,"analyst_comment":body.comment}
        inv.state={**inv.state,"approval_status":status}
        audit(
            db,inv.id,"POLICY_DECISION","Fresh approval policy check recorded.",
            actor="deterministic policy engine",details=check.model_dump(),
        )
        audit(db,inv.id,"APPROVAL_RECORDED",f"{ANALYST} {status.lower()} {r.action}.",actor=ANALYST,details={"comment":body.comment,"approved":body.approved})
        transition(db,inv,status)
        db.flush()
        return investigation_view(db,inv)

@api.post("/resolutions/{id}/execute")
def execute(id: str, body: ExecutionInput):
    with guarded_write() as db:
        r=db.scalar(select(Resolution).where(Resolution.id==id).with_for_update())
        if not r:
            raise HTTPException(404,"Resolution not found")
        inv=require(db,Investigation,r.investigation_id)
        if r.status=="EXECUTED":
            if r.idempotency_key!=body.idempotency_key:
                raise HTTPException(409,"Already executed; use the original idempotency key to retrieve the same result")
            return investigation_view(db,inv)
        approval=db.scalar(select(Approval).where(Approval.resolution_id==r.id))
        if r.status!="APPROVED" or inv.status!="APPROVED" or not approval or not approval.data["approved"]:
            raise HTTPException(403,"Explicit analyst approval is required before simulated execution")
        p,check=fresh_policy(db,inv)
        if not check.allowed or r.action!=permitted_action(p,check):
            audit(db,inv.id,"EXECUTION_BLOCKED","Fresh policy check blocked execution.",details=check.model_dump())
            r.status="BLOCKED"
            transition(db,inv,"ESCALATED")
            db.flush()
            return investigation_view(db,inv)
        if db.scalar(select(Resolution.id).where(Resolution.idempotency_key==body.idempotency_key)):
            raise HTTPException(409,"Idempotency key belongs to a different resolution")
        r.status,r.idempotency_key="EXECUTED",body.idempotency_key
        result={"simulated":True,"action":r.action,"status":"COMPLETED","executed_at":now(),
                "idempotency_key":body.idempotency_key,"message":"Simulation completed. No real money moved. No external notification was sent."}
        inv.state={**inv.state,"execution_result":result}
        audit(db,inv.id,"POLICY_DECISION","Fresh execution policy check passed.",details=check.model_dump())
        audit(db,inv.id,"SIMULATED_EXECUTION",f"Simulated {r.action} completed. No real money moved.",actor=ANALYST,details=result)
        transition(db,inv,"RESOLVED")
        db.flush()
        return investigation_view(db,inv)

app.include_router(api)
static=Path(__file__).resolve().parents[2]/"bankops"/"dist"/"public"
if static.exists():
    from fastapi.staticfiles import StaticFiles
    assets=static/"assets"
    if assets.exists():
        app.mount("/assets",StaticFiles(directory=assets),name="assets")
    @app.get("/{path:path}",include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404,"API route not found")
        return FileResponse(static/"index.html")
