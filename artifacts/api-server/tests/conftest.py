import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "artifacts" / "api-server"))

from bankops import app as app_module, demo_limits
from bankops import models, runtime, service, seed as seed_module
from bankops.agents import investigation, root_cause, resolution, audit
from bankops.schemas import AuditOutput, ResolutionOutput, RootCauseOutput


@pytest.fixture
def demo(monkeypatch):
    """Isolate every API test in its own temporary PostgreSQL schema."""
    demo_limits.reset_for_tests()
    schema = f"bankops_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(models.engine.url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    test_engine = create_engine(
        models.engine.url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    models.Base.metadata.create_all(test_engine)
    TestSession = sessionmaker(test_engine, expire_on_commit=False)

    for module in (app_module, runtime, service, seed_module):
        monkeypatch.setattr(module, "Session", TestSession)

    monkeypatch.setattr(app_module, "seed", seed_module.seed)

    async def partial_tool_selection(names):
        # Deliberately select only one of the evidence tools.
        return ["get_payment_details"]

    async def stub_reason(schema_type, role, context, system_prompt=None):
        if role == "Root Cause Agent":
            code = context["return_code"]
            payment_id = context["payment_id"]
            if payment_id == "PAY-10490":
                return RootCauseOutput(
                    kind="root_cause_diagnosis",
                    classification="PROCESSING_ERROR",
                    confidence=0.95,
                    diagnosis="The processor timeout is unverified and settlement status is unknown.",
                    deciding_evidence=["EV-STATUS"],
                    ruled_out=[{"cause":"ACCOUNT_RESTRICTION","reason":"The account record remains active."}],
                    open_questions=["Did the original payment settle?"],
                )
            classification = {
                "R01": "INSUFFICIENT_FUNDS",
                "R02": "ACCOUNT_CLOSED",
                "R03": "INVALID_ACCOUNT_INFO",
                "R04": "INVALID_ACCOUNT_INFO",
                "R08": "AUTHORIZATION_ISSUE",
                "R29": "AUTHORIZATION_ISSUE",
                "TIMEOUT": "PROCESSING_ERROR",
                "DUPLICATE": "DUPLICATE_PAYMENT",
                "RESTRICTED": "ACCOUNT_RESTRICTION",
            }.get(code, "UNKNOWN")
            diagnosis = {
                "PAY-10482": "Available funds after holds did not cover the returned debit.",
                "PAY-10491": "An active restriction blocks account remediation.",
                "PAY-10503": "Verified processor timeout qualifies for simulated retry review.",
            }.get(payment_id, f"The {code} exception has a matching synthetic cause.")
            evidence_id = {
                "PAY-10482": ["EV-PAYMENT", "EV-BALANCE"],
                "PAY-10491": ["EV-RISK-SIGNALS"],
                "PAY-10503": ["EV-STATUS"],
            }.get(payment_id, ["EV-PAYMENT"])
            return RootCauseOutput(
                kind="root_cause_diagnosis",
                classification=classification,
                confidence=0.95,
                diagnosis=diagnosis,
                deciding_evidence=evidence_id,
                ruled_out=[{"cause":"PROCESSING_ERROR","reason":"No processor fault was recorded."}],
                open_questions=[],
            )
        if role == "Resolution Agent":
            action = context["permitted_action"]
            failed = context["failed_check_codes"]
            if "SETTLEMENT_UNKNOWN" in failed or "TIMEOUT_UNVERIFIED" in failed:
                return ResolutionOutput(
                    kind="resolution_action_plan",
                    headline="Escalation plan assigns processor-status confirmation.",
                    action=action,
                    next_steps=[
                        {"number":1,"owner":"Payment processor / operations team",
                         "task":"Confirm settlement status with the payment processor before any retry decision."},
                    ],
                    if_approved="Approval remains unavailable until specialist review is complete.",
                    if_rejected="Record the rejection and return the case to operations.",
                    recommendation_changes=["If the processor confirms non-settlement, reassess retry eligibility."],
                )
            if action == "CUSTOMER_NOTIFICATION":
                headline = "Customer contact is the next assigned operations step."
                next_steps = [{"number":1,"owner":"Analyst","task":"Prepare a synthetic customer notification record."}]
                approved = "The simulated notification action is recorded; no message is sent."
                rejected = "The case returns to operations without execution."
                changes = ["New confirmed funds may support a later review."]
            elif action == "RETRY_PAYMENT":
                headline = "The safe retry awaits explicit analyst approval."
                next_steps = [{"number":1,"owner":"Analyst","task":"Approve the simulated retry in the case view."}]
                approved = "A simulated execution request becomes available after approval."
                rejected = "No retry will be simulated after rejection."
                changes = ["New processor evidence may alter retry eligibility."]
            else:
                headline = "Risk review remains assigned to the specialist team."
                next_steps = [{"number":1,"owner":"Risk team","task":"Review the restriction and document the outcome."}]
                approved = "Approval remains blocked while specialist review is pending."
                rejected = "Keep the case escalated for specialist review."
                changes = ["A cleared restriction permits a fresh policy assessment."]
            return ResolutionOutput(
                kind="resolution_action_plan", headline=headline, action=action,
                next_steps=next_steps, if_approved=approved, if_rejected=rejected,
                recommendation_changes=changes,
            )
        if role == "Audit Agent":
            payment_id = context["payment_id"]
            state = context["current_state"]
            headline = f"Audit record prepared for {payment_id}: {state}; no execution."
            return AuditOutput(
                kind="audit_record",
                headline=headline,
                chronology=[
                    {
                        "order":event["order"],
                        "actor":event["actor"],
                        "action":f"Recorded {event['event_type'].replace('_', ' ').lower()}.",
                        "state":state,
                    }
                    for event in context["events"]
                ],
                current_state=state,
                execution_status="NOT_EXECUTED",
            )
        raise AssertionError(f"Unexpected LLM role: {role}")

    monkeypatch.setattr(investigation, "choose_tools", partial_tool_selection)
    for module in (root_cause, resolution, audit):
        monkeypatch.setattr(module, "reason", stub_reason)

    try:
        with TestClient(app_module.app) as client:
            yield client, TestSession
    finally:
        demo_limits.reset_for_tests()
        test_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()
