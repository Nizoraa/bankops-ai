"""Application-owned persistence and failure handling around the pure agent graph."""
import asyncio
import logging
import threading
import time
import weakref
from contextlib import contextmanager
from datetime import datetime
from .models import Session, Investigation, AgentRun, Resolution, Finding, uid, now
from .service import audit, transition, require, audit_view
from .schemas import CURRENT_SCHEMA_VERSION
from .tools import BankingTools
from .agents.orchestrator import build_graph, completion

logger = logging.getLogger("bankops")
CASE_CONCURRENCY = 2
_limiters = weakref.WeakKeyDictionary()
database_write_lock = threading.RLock()
active_tasks: set[asyncio.Task] = set()
reset_generation = 0
reset_in_progress = False

OUTPUT_KIND_BY_AGENT = {
    "Payment Orchestrator": "orchestrator_status",
    "Investigation Agent": "investigation_facts",
    "Payment Intelligence Agent": "return_code_reference",
    "Risk & Policy Agent": "risk_policy",
    "Root Cause Agent": "root_cause_diagnosis",
    "Resolution Agent": "resolution_action_plan",
    "Audit Agent": "audit_record",
}


def _persisted_output(agent_name, output):
    data = output.model_dump()
    data["kind"] = OUTPUT_KIND_BY_AGENT[agent_name]
    data["schema_version"] = CURRENT_SCHEMA_VERSION
    return data


class ResetGenerationChanged(Exception):
    """An investigation belongs to a demo state that has already been reset."""


class DemoResetInProgress(Exception):
    """A mutating request arrived while the demo reset is being applied."""


def current_generation():
    with database_write_lock:
        return reset_generation


def assert_generation(expected):
    with database_write_lock:
        if expected != reset_generation:
            raise ResetGenerationChanged


@contextmanager
def guarded_transaction(session_factory=Session, expected_generation=None):
    """Serialize only short database writes with reset and reject stale agent writes."""
    with database_write_lock:
        if expected_generation is not None and expected_generation != reset_generation:
            raise ResetGenerationChanged
        if reset_in_progress:
            raise DemoResetInProgress
        with session_factory.begin() as db:
            yield db


def begin_reset():
    global reset_generation, reset_in_progress
    with database_write_lock:
        if reset_in_progress:
            raise DemoResetInProgress
        reset_in_progress = True
        reset_generation += 1
        return reset_generation


def finish_reset():
    global reset_in_progress
    with database_write_lock:
        reset_in_progress = False


def _case_limiter():
    loop = asyncio.get_running_loop()
    limiter = _limiters.get(loop)
    if limiter is None:
        limiter = asyncio.Semaphore(CASE_CONCURRENCY)
        _limiters[loop] = limiter
    return limiter


def _track_task(coro):
    task = asyncio.create_task(coro)
    active_tasks.add(task)

    def discard(done):
        active_tasks.discard(done)
        if not done.cancelled():
            error = done.exception()
            if error:
                logger.error("Background investigation task failed: %s", type(error).__name__,
                             exc_info=(type(error), error, error.__traceback__))

    task.add_done_callback(discard)
    return task


def schedule_investigation(app, investigation_id, generation=None):
    generation = current_generation() if generation is None else generation
    return _track_task(run_investigation(app, investigation_id, generation))


async def _run_batch(app, investigation_ids, generation):
    assert_generation(generation)
    tasks = [schedule_investigation(app, iid, generation) for iid in investigation_ids]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def schedule_batch(app, investigation_ids):
    generation = current_generation()
    return _track_task(_run_batch(app, investigation_ids, generation))


async def cancel_active_tasks(timeout=0.05):
    """Request cancellation promptly; generation checks fence any uncooperative model call."""
    tasks = tuple(active_tasks)
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)
    return len(tasks)

async def execute_graph(app, initial, generation):
    tools = BankingTools(app, initial["payment_id"])

    def instrument(agent_name, fn):
        async def node(state):
            assert_generation(generation)
            rid, started = uid("RUN-"), time.monotonic()
            with guarded_transaction(Session, generation) as db:
                db.add(AgentRun(id=rid, investigation_id=state["investigation_id"],
                    agent_name=agent_name, status="RUNNING", input=dict(state),
                    summary="Reviewing synthetic evidence…"))
                audit(db, state["investigation_id"], "AGENT_STARTED", f"{agent_name} started", actor=agent_name)
            try:
                output = await fn(state, tools)
                assert_generation(generation)
                data = _persisted_output(agent_name, output)
                if agent_name == "Investigation Agent":
                    update = data
                    summary = data["headline"]
                elif agent_name == "Payment Intelligence Agent":
                    update = {"payment_intelligence": data}
                    summary = data["headline"]
                elif agent_name == "Risk & Policy Agent":
                    update = {"risk_assessment": data}
                    check = data["policy_check"]
                    summary = data["headline"]
                    with guarded_transaction(Session, generation) as db:
                        audit(db, state["investigation_id"], "POLICY_DECISION", summary,
                              actor="deterministic policy engine", details=check)
                elif agent_name == "Root Cause Agent":
                    update = {"root_cause": data}
                    summary = f"Diagnosis classified as {data['classification']} ({data['confidence']:.0%} confidence)."
                    with guarded_transaction(Session, generation) as db:
                        db.add(Finding(id=uid("FND-"), investigation_id=state["investigation_id"], data=data))
                elif agent_name == "Resolution Agent":
                    update = {"resolution_recommendation": data}
                    summary = data["headline"]
                else:
                    update = {"audit_summary": data["headline"]}
                    summary = data["headline"]
                assert_generation(generation)
                with guarded_transaction(Session, generation) as db:
                    run = require(db, AgentRun, rid)
                    run.status, run.output, run.summary = "COMPLETED", data, summary
                    run.duration_ms, run.completed_at = int((time.monotonic()-started)*1000), now()
                    audit(db, state["investigation_id"], "AGENT_COMPLETED", summary,
                          actor=agent_name, details={"agent_run_id": rid})
                    db.flush()
                    update["audit_events"] = audit_view(db, state["investigation_id"])
                    inv = require(db, Investigation, state["investigation_id"])
                    inv.state = {
                        **inv.state,
                        "schema_version": CURRENT_SCHEMA_VERSION,
                        **update,
                    }
                return update
            except (asyncio.CancelledError, ResetGenerationChanged):
                raise
            except Exception:
                try:
                    with guarded_transaction(Session, generation) as db:
                        run = require(db, AgentRun, rid)
                        run.status, run.summary = "FAILED", "Agent failed safely. No action was authorized or executed."
                        run.duration_ms, run.completed_at = int((time.monotonic()-started)*1000), now()
                        audit(db, state["investigation_id"], "AGENT_FAILED", run.summary, actor=agent_name)
                except (ResetGenerationChanged, DemoResetInProgress):
                    raise ResetGenerationChanged
                raise
        return node

    return await build_graph(instrument).ainvoke(initial)

async def run_investigation(app, iid, generation=None):
    generation = current_generation() if generation is None else generation
    try:
        async with _case_limiter():
            assert_generation(generation)
            with Session() as db:
                inv = require(db, Investigation, iid)
                state = dict(inv.state)
            result = await execute_graph(app, state, generation)
            assert_generation(generation)
            rec = result["resolution_recommendation"]
            supervisor = completion(result)
            supervisor_data = _persisted_output("Payment Orchestrator", supervisor)
            status = supervisor.current_status
            with guarded_transaction(Session, generation) as db:
                inv = require(db, Investigation, iid)
                inv.state = {**inv.state, **result, **supervisor_data,
                             "audit_summary": result.get("audit_summary")}
                db.add(Resolution(id=uid("RES-"), investigation_id=iid, action=rec["action"],
                    status="BLOCKED" if status == "ESCALATED" else "PENDING",
                    data={"action_plan": rec}))
                transition(db, inv, status)
                supervisor_run = db.query(AgentRun).filter_by(
                    investigation_id=iid, agent_name="Payment Orchestrator", status="RUNNING").first()
                if supervisor_run:
                    supervisor_run.status = "COMPLETED"
                    supervisor_run.output = supervisor_data
                    supervisor_run.completed_at = now()
                    supervisor_run.duration_ms = int((datetime.fromisoformat(now()) -
                        datetime.fromisoformat(supervisor_run.started_at)).total_seconds()*1000)
                    supervisor_run.summary = supervisor.summary
                    audit(db, iid, "AGENT_COMPLETED", supervisor.summary, actor="Payment Orchestrator")
    except (asyncio.CancelledError, ResetGenerationChanged, DemoResetInProgress):
        return
    except Exception as exc:
        if not _generation_is_current(generation):
            return
        logger.exception("Investigation failed: %s (%s)", iid, type(exc).__name__)
        try:
            with guarded_transaction(Session, generation) as db:
                inv = require(db, Investigation, iid)
                inv.state = {**inv.state, "error":"Investigation could not complete. No action was authorized. You may retry this failed investigation.",
                             "approval_status":"NOT_PERMITTED"}
                transition(db, inv, "FAILED")
                for run in db.query(AgentRun).filter_by(investigation_id=iid, status="RUNNING"):
                    run.status, run.completed_at, run.summary = "FAILED", now(), "Investigation stopped safely."
                audit(db, iid, "INVESTIGATION_FAILED", "Investigation stopped safely; no action executed.",
                      details={"error_type":type(exc).__name__})
        except (ResetGenerationChanged, DemoResetInProgress):
            return


def _generation_is_current(expected):
    with database_write_lock:
        return expected == reset_generation
