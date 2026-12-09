import asyncio
import json
import re
import threading
import time

import pytest
from sqlalchemy import select

from bankops.models import AuditEvent, Payment, Investigation, AgentRun, Finding, Resolution, Approval
from bankops import demo_limits
from bankops.policy import evaluate, permitted_action
from bankops.schemas import (
    AuditOutput,
    CURRENT_SCHEMA_VERSION,
    InvestigationOutput,
    IntelligenceOutput,
    OrchestratorOutput,
    PolicyCheck,
    RiskOutput,
    RootCauseOutput,
    ResolutionOutput,
)
from bankops.agents.investigation import run as run_investigation_agent
from bankops.seed import PAYMENT_ROWS
from bankops.service import normalize_agent_output


def wait_for_case(client, investigation_id, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/investigations/{investigation_id}")
        assert response.status_code == 200, response.text
        case = response.json()
        if case["status"] != "INVESTIGATING":
            return case
        time.sleep(0.01)
    raise AssertionError(f"Investigation {investigation_id} did not reach a terminal review state")


def risk_policy_result(case):
    run = next(
        run for run in case["agent_runs"]
        if run["agent_name"] == "Risk & Policy Agent"
    )
    return run["output"]["policy_check"]


def assert_demo_tables_empty(Session):
    with Session() as db:
        assert db.scalar(select(Investigation.id).limit(1)) is None
        assert db.scalar(select(AgentRun.id).limit(1)) is None
        assert db.scalar(select(Finding.id).limit(1)) is None
        assert db.scalar(select(Resolution.id).limit(1)) is None
        assert db.scalar(select(Approval.id).limit(1)) is None
        assert db.scalar(select(AuditEvent.id).limit(1)) is None


def test_agent_output_arrays_default_to_empty_lists():
    policy = PolicyCheck(allowed=False, retry_allowed=False)
    outputs = [
        InvestigationOutput(
            kind="investigation_facts", headline="facts", payment_data={},
            payment_status={}, account_data={},
        ),
        RiskOutput(
            kind="risk_policy", headline="policy", policy_check=policy,
            permitted_action="ESCALATE",
        ),
        RootCauseOutput(
            kind="root_cause_diagnosis", classification="UNKNOWN",
            confidence=0.0, diagnosis="No diagnosis.",
        ),
        ResolutionOutput(
            kind="resolution_action_plan", headline="Plan", action="ESCALATE",
            if_approved="No approval.", if_rejected="Remain escalated.",
        ),
        AuditOutput(
            kind="audit_record", headline="Record", current_state="ESCALATED",
            execution_status="NOT_EXECUTED",
        ),
    ]
    for output in outputs:
        dumped = output.model_dump()
        for field in {
            "investigation_facts": ("transaction_history", "risk_signals", "evidence"),
            "risk_policy": ("signal_evidence_ids",),
            "root_cause_diagnosis": ("deciding_evidence", "ruled_out", "open_questions"),
            "resolution_action_plan": ("next_steps", "recommendation_changes"),
            "audit_record": ("chronology",),
        }.get(dumped["kind"], ()):
            assert dumped[field] == []
    assert policy.model_dump()["checks"] == []
    assert policy.model_dump()["reasons"] == []
    assert policy.model_dump()["rules_checked"] == []
    assert policy.model_dump()["handling_rule"] is None
    assert policy.model_dump()["informational_notes"] == []


def test_legacy_investigation_response_is_normalized_and_marked(demo):
    client, Session = demo
    legacy_id = "INV-LEGACY-SHAPE"
    with Session.begin() as db:
        payment = db.get(Payment, "PAY-10482")
        payment.status = "AWAITING_APPROVAL"
        db.add(Investigation(
            id=legacy_id,
            payment_id=payment.id,
            status="AWAITING_APPROVAL",
            state={
                "investigation_id": legacy_id,
                "payment_id": payment.id,
                "root_cause": {
                    "classification": "PROCESSING_ERROR",
                    "confidence": 0.8,
                    "explanation": "Legacy root cause explanation.",
                    "supporting_evidence": ["Available balance did not cover debit."],
                    "alternative_causes": ["ACCOUNT_RESTRICTION"],
                },
                "evidence": [{
                    "label": "Payment status",
                    "value": "UNKNOWN",
                    "source": "Mock payments API",
                }],
                "audit_events": [],
            },
        ))
        db.flush()
        db.add(Resolution(
            id="RES-LEGACY-SHAPE",
            investigation_id=legacy_id,
            action="ESCALATE",
            status="PENDING",
            data={
                "rationale": "Legacy recommendation rationale.",
                "policy_check": {"allowed": False},
            },
        ))
        db.add(AgentRun(
            id="RUN-LEGACY-SHAPE",
            investigation_id=legacy_id,
            agent_name="Root Cause Agent",
            status="COMPLETED",
            input={},
            output={
                "classification": "PROCESSING_ERROR",
                "confidence": 0.8,
                "explanation": "Legacy run output.",
            },
            summary="Legacy run summary remains visible.",
        ))

    response = client.get(f"/api/v1/investigations/{legacy_id}")
    assert response.status_code == 200, response.text
    case = response.json()
    assert case["schema_version"] == 1
    assert case["compatibility_notice"] == (
        "Created with an older agent version — reset or re-run to see the new format."
    )
    assert case["root_cause"]["diagnosis"] == "Legacy root cause explanation."
    assert case["root_cause"]["deciding_evidence"] == []
    assert case["root_cause"]["ruled_out"] == []
    assert case["root_cause"]["open_questions"] == []
    assert case["evidence"][0]["id"] == "EV-LEGACY-001"
    assert case["resolution"]["action_plan"]["next_steps"] == []
    assert case["resolution"]["action_plan"]["recommendation_changes"] == []
    assert case["agent_runs"][0]["legacy_output"] is True
    assert "output" not in case["agent_runs"][0]
    assert case["agent_runs"][0]["summary"] == "Legacy run summary remains visible."


def test_run_serializer_accepts_older_or_missing_version_and_does_not_mark_case_legacy(demo):
    client, Session = demo
    investigation_id = "INV-COMPATIBLE-RUNS"
    root_output = RootCauseOutput(
        kind="root_cause_diagnosis",
        classification="PROCESSING_ERROR",
        confidence=0.8,
        diagnosis="The processor status supports a processing error.",
    ).model_dump()
    root_output["schema_version"] = 1
    resolution_output = ResolutionOutput(
        kind="resolution_action_plan",
        headline="A safe action plan is ready.",
        action="ESCALATE",
        if_approved="Remain blocked.",
        if_rejected="Keep the case escalated.",
    ).model_dump()
    resolution_output.pop("kind")
    resolution_output.pop("schema_version")
    risk_output = RiskOutput(
        kind="risk_policy",
        schema_version=1,
        headline="Legacy policy record.",
        policy_check={
            "allowed": True,
            "retry_allowed": False,
            "checks": [],
            "reasons": [],
            "rules_checked": [],
        },
        permitted_action="CUSTOMER_NOTIFICATION",
    ).model_dump()

    with Session.begin() as db:
        payment = db.get(Payment, "PAY-10492")
        payment.status = "INVESTIGATING"
        db.add(Investigation(
            id=investigation_id,
            payment_id=payment.id,
            status="INVESTIGATING",
            state={
                "schema_version": CURRENT_SCHEMA_VERSION,
                "approval_status": "PENDING",
                "audit_events": [],
                "evidence": [],
            },
        ))
        db.flush()
        db.add_all([
            AgentRun(
                id="RUN-COMPAT-OLD",
                investigation_id=investigation_id,
                agent_name="Root Cause Agent",
                status="COMPLETED",
                input={},
                output=root_output,
                summary="The compatible output uses schema version one.",
                started_at="2026-01-01T00:00:00+00:00",
            ),
            AgentRun(
                id="RUN-COMPAT-MISSING",
                investigation_id=investigation_id,
                agent_name="Resolution Agent",
                status="COMPLETED",
                input={},
                output=resolution_output,
                summary="The compatible output omitted kind and version.",
                started_at="2026-01-01T00:00:01+00:00",
            ),
            AgentRun(
                id="RUN-COMPAT-INVALID",
                investigation_id=investigation_id,
                agent_name="Audit Agent",
                status="COMPLETED",
                input={},
                output={"headline": "This old shape is not parseable."},
                summary="This run falls back individually.",
                started_at="2026-01-01T00:00:02+00:00",
            ),
            AgentRun(
                id="RUN-COMPAT-OLD-POLICY",
                investigation_id=investigation_id,
                agent_name="Risk & Policy Agent",
                status="COMPLETED",
                input={},
                output=risk_output,
                summary="Legacy policy shape receives default handling fields.",
                started_at="2026-01-01T00:00:03+00:00",
            ),
        ])

    case_response = client.get(f"/api/v1/investigations/{investigation_id}")
    timeline_response = client.get(f"/api/v1/investigations/{investigation_id}/timeline")
    assert case_response.status_code == 200, case_response.text
    assert timeline_response.status_code == 200, timeline_response.text
    case = case_response.json()
    case_runs = case["agent_runs"]
    timeline_runs = timeline_response.json()
    assert case_runs == timeline_runs
    assert case["compatibility_notice"] is None
    by_id = {run["id"]: run for run in case_runs}
    assert by_id["RUN-COMPAT-OLD"]["output"]["schema_version"] == 1
    assert by_id["RUN-COMPAT-OLD"]["output"]["kind"] == "root_cause_diagnosis"
    assert by_id["RUN-COMPAT-MISSING"]["output"]["schema_version"] == CURRENT_SCHEMA_VERSION
    assert by_id["RUN-COMPAT-MISSING"]["output"]["kind"] == "resolution_action_plan"
    assert by_id["RUN-COMPAT-INVALID"]["legacy_output"] is True
    assert "output" not in by_id["RUN-COMPAT-INVALID"]
    old_policy = by_id["RUN-COMPAT-OLD-POLICY"]["output"]["policy_check"]
    assert old_policy["handling_rule"] is None
    assert old_policy["informational_notes"] == []


def test_pay_10492_keeps_all_agent_outputs_structured_and_serializers_match(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10492"})
    assert response.status_code == 200, response.text
    case = wait_for_case(client, response.json()["id"])
    timeline_response = client.get(f"/api/v1/investigations/{case['id']}/timeline")
    assert timeline_response.status_code == 200, timeline_response.text
    timeline = timeline_response.json()
    assert case["agent_runs"] == timeline
    assert len(timeline) == 7
    schemas = {
        "orchestrator_status": OrchestratorOutput,
        "investigation_facts": InvestigationOutput,
        "return_code_reference": IntelligenceOutput,
        "risk_policy": RiskOutput,
        "root_cause_diagnosis": RootCauseOutput,
        "resolution_action_plan": ResolutionOutput,
        "audit_record": AuditOutput,
    }
    for run in timeline:
        output = run.get("output")
        assert output is not None, run["agent_name"]
        assert run.get("legacy_output") is not True
        assert output["schema_version"] == CURRENT_SCHEMA_VERSION
        assert output["kind"] in schemas
        assert schemas[output["kind"]].model_validate(output).model_dump() == output


@pytest.mark.parametrize("schema_version", [1, None])
def test_valid_agent_output_normalizes_across_schema_versions(schema_version):
    output = RootCauseOutput(
        kind="root_cause_diagnosis",
        classification="PROCESSING_ERROR",
        confidence=0.9,
        diagnosis="The processor response indicates a processing error.",
    ).model_dump()
    if schema_version is None:
        output.pop("schema_version")
        output.pop("kind")
    else:
        output["schema_version"] = schema_version

    normalized = normalize_agent_output(output, "Root Cause Agent")
    assert normalized is not None
    assert normalized["kind"] == "root_cause_diagnosis"
    assert normalized["schema_version"] == (CURRENT_SCHEMA_VERSION if schema_version is None else schema_version)


@pytest.mark.parametrize(
    ("code", "action", "retry"),
    [
        ("R01", "CUSTOMER_NOTIFICATION", False),
        ("R02", "MARK_NON_RETRYABLE", False),
        ("R03", "REQUEST_ACCOUNT_CORRECTION", False),
        ("R04", "REQUEST_ACCOUNT_CORRECTION", False),
        ("R08", "ESCALATE", False),
        ("R29", "ESCALATE", False),
        ("TIMEOUT", "RETRY_PAYMENT", True),
        ("DUPLICATE", "MARK_NON_RETRYABLE", False),
        ("RESTRICTED", "ESCALATE", False),
    ],
)
def test_deterministic_policy_for_each_return_code(code, action, retry):
    payment = {
        "return_code": code,
        "amount": 500,
        "ach_type": "ACH_CREDIT",
    }
    account = {"status": "ACTIVE", "available_balance": 1000}
    status = {
        "settlement_status": "NOT_SETTLED",
        "verified": True,
        "duplicate_reference": False,
        "retry_count": 0,
    }
    check = evaluate(payment, account, [], status)
    assert check.retry_allowed is retry
    assert permitted_action(payment, check) == action
    reasons = {reason.code for reason in check.reasons}
    assert all(item.reason_code is None or not item.passed for item in check.checks)
    assert {
        item.reason_code for item in check.checks if not item.passed
    } <= reasons


@pytest.mark.parametrize(
    ("return_code", "rule_action"),
    [
        ("R02", "MARK_NON_RETRYABLE"),
        ("R03", "REQUEST_ACCOUNT_CORRECTION"),
        ("R04", "REQUEST_ACCOUNT_CORRECTION"),
        ("DUPLICATE", "MARK_NON_RETRYABLE"),
    ],
)
def test_return_code_handling_rules_are_not_failed_checks(return_code, rule_action):
    check = evaluate(
        {"return_code": return_code, "amount": 500, "ach_type": "ACH_DEBIT"},
        {"status": "ACTIVE", "available_balance": 1000},
        [],
        {"settlement_status": "NOT_SETTLED", "verified": True,
         "duplicate_reference": False, "retry_count": 0},
    )

    assert all(item.passed for item in check.checks)
    assert check.reasons == []
    assert check.handling_rule.code == return_code
    assert check.handling_rule.action == rule_action
    assert check.handling_rule.rule_text


def test_r01_is_handling_guidance_not_a_failed_check():
    check = evaluate(
        {"return_code": "R01", "amount": 2500, "ach_type": "ACH_DEBIT"},
        {"status": "ACTIVE", "available_balance": 1800},
        [],
        {"settlement_status": "NOT_SETTLED", "verified": True,
         "duplicate_reference": False, "retry_count": 0},
    )

    assert sum(not item.passed for item in check.checks) == 0
    assert check.reasons == []
    assert check.handling_rule.code == "R01"
    assert check.handling_rule.action == "CUSTOMER_NOTIFICATION"
    assert "notify the customer" in check.handling_rule.rule_text.lower()
    assert "do not automatically retry" in check.handling_rule.rule_text.lower()
    assert "current available balance ($1,800.00)" in check.informational_notes[0].lower()


@pytest.mark.parametrize("signal_type", ["RESTRICTION", "FRAUD", "COMPLIANCE"])
def test_blocking_risk_signal_cannot_be_overridden(signal_type):
    payment = {"return_code": "TIMEOUT", "amount": 500, "ach_type": "ACH_CREDIT"}
    account = {"status": "ACTIVE", "available_balance": 1000}
    status = {
        "settlement_status": "NOT_SETTLED",
        "verified": True,
        "duplicate_reference": False,
        "retry_count": 0,
    }
    check = evaluate(payment, account, [{"type": signal_type, "active": True}], status)
    assert check.allowed is False
    assert check.retry_allowed is False
    assert permitted_action(payment, check) == "ESCALATE"
    assert any("cannot be overridden" in reason.message for reason in check.reasons)


@pytest.mark.parametrize(
    ("payment", "account", "status", "reason_code"),
    [
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_CREDIT"},
         {"status": "ACTIVE", "available_balance": 500},
         {"settlement_status": "UNKNOWN", "verified": True, "duplicate_reference": False, "retry_count": 0},
         "SETTLEMENT_UNKNOWN"),
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_CREDIT"},
         {"status": "ACTIVE", "available_balance": 500},
         {"settlement_status": "NOT_SETTLED", "verified": False, "duplicate_reference": False, "retry_count": 0},
         "TIMEOUT_UNVERIFIED"),
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_CREDIT"},
         {"status": "ACTIVE", "available_balance": 500},
         {"settlement_status": "NOT_SETTLED", "verified": True, "duplicate_reference": True, "retry_count": 0},
         "DUPLICATE_PAYMENT_REFERENCE"),
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_CREDIT"},
         {"status": "ACTIVE", "available_balance": 500},
         {"settlement_status": "NOT_SETTLED", "verified": True, "duplicate_reference": False, "retry_count": 2},
         "RETRY_LIMIT_REACHED"),
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_CREDIT"},
         {"status": "CLOSED", "available_balance": 500},
         {"settlement_status": "NOT_SETTLED", "verified": True, "duplicate_reference": False, "retry_count": 0},
         "ACCOUNT_NOT_ACTIVE"),
        ({"return_code": "TIMEOUT", "amount": 200, "ach_type": "ACH_DEBIT"},
         {"status": "ACTIVE", "available_balance": 100},
         {"settlement_status": "NOT_SETTLED", "verified": True, "duplicate_reference": False, "retry_count": 0},
         "INSUFFICIENT_AVAILABLE_BALANCE"),
    ],
)
def test_timeout_policy_identifies_each_failed_retry_precondition(payment, account, status, reason_code):
    check = evaluate(payment, account, [], status)
    reasons = {reason.code: reason.message for reason in check.reasons}
    assert check.retry_allowed is False
    assert reason_code in reasons
    assert reasons[reason_code]


@pytest.mark.parametrize(
    ("return_code", "reason_code", "phrase"),
    [
        ("R08", "R08_PAYMENT_STOPPED", "payment was stopped"),
        ("R29", "R29_CORPORATE_PAYMENT_UNAUTHORIZED", "not authorized"),
    ],
)
def test_authorization_returns_have_specific_escalation_reasons(return_code, reason_code, phrase):
    payment = {"return_code": return_code, "amount": 500, "ach_type": "ACH_DEBIT"}
    account = {"status": "ACTIVE", "available_balance": 1000}
    check = evaluate(payment, account, [], {
        "settlement_status": "NOT_SETTLED",
        "verified": True,
        "duplicate_reference": False,
        "retry_count": 0,
    })
    reasons = {reason.code: reason.message for reason in check.reasons}
    assert permitted_action(payment, check) == "ESCALATE"
    assert phrase in reasons[reason_code]


def test_pay_10482_insufficient_funds_awaits_approval_and_never_retries(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10482"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    assert result["status"] == "AWAITING_APPROVAL"
    assert result["root_cause"]["classification"] == "INSUFFICIENT_FUNDS"
    assert result["resolution"]["action"] == "CUSTOMER_NOTIFICATION"
    policy_check = risk_policy_result(result)
    assert policy_check["retry_allowed"] is False
    assert sum(not item["passed"] for item in policy_check["checks"]) == 0
    assert policy_check["handling_rule"]["code"] == "R01"
    assert policy_check["handling_rule"]["action"] == "CUSTOMER_NOTIFICATION"
    assert "notify the customer" in policy_check["handling_rule"]["rule_text"].lower()
    assert not policy_check["reasons"]
    assert result["approval_status"] == "PENDING"
    assert client.post(
        f"/api/v1/resolutions/{result['resolution']['id']}/execute",
        json={"idempotency_key": "must-not-run-before-approval"},
    ).status_code == 403


def test_pay_10489_r01_note_does_not_use_current_balance_as_presentment_evidence(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10489"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])

    risk_output = next(
        run["output"] for run in result["agent_runs"]
        if run["agent_name"] == "Risk & Policy Agent"
    )
    policy_check = risk_output["policy_check"]
    assert sum(not item["passed"] for item in policy_check["checks"]) == 0
    assert policy_check["handling_rule"]["code"] == "R01"
    assert policy_check["informational_notes"] == [
        "Current available balance ($39,600.00) now covers the amount. "
        "It does not show the balance when the debit was presented, so it doesn't contradict the R01 return."
    ]

    root_cause = result["root_cause"]
    assert "insufficient funds at presentment" in root_cause["diagnosis"].lower()
    assert "does not establish the balance then" in root_cause["diagnosis"].lower()
    assert any("balance when the debit was presented" in question.lower()
               for question in root_cause["open_questions"])
    combined_output = json.dumps([
        run.get("output", {}) for run in result["agent_runs"]
    ]).lower()
    assert "available balance is $39,600.00 for a $960.00 debit" not in combined_output
    assert "funds were sufficient at presentment" not in combined_output
    assert "the r01 return was an error" not in combined_output


def test_pay_10491_escalates_and_refuses_approval(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10491"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    assert result["status"] == "ESCALATED"
    assert result["resolution"]["action"] == "ESCALATE"
    assert risk_policy_result(result)["allowed"] is False
    assert any(
        reason["code"] == "RISK_RESTRICTION_SIGNAL"
        for reason in risk_policy_result(result)["reasons"]
    )
    assert result["approval_status"] == "NOT_PERMITTED"
    assert client.post(
        f"/api/v1/resolutions/{result['resolution']['id']}/approve",
        json={"approved": True, "comment": "Attempt to override"},
    ).status_code == 409


def test_pay_10486_r08_shows_specific_escalation_reason(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10486"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    assert result["status"] == "ESCALATED"
    assert result["resolution"]["action"] == "ESCALATE"

    risk = risk_policy_result(result)
    assert risk["handling_rule"]["code"] == "R08"
    assert risk["handling_rule"]["action"] == "ESCALATE"
    reason = next(reason for reason in risk["reasons"] if reason["code"] == "R08_PAYMENT_STOPPED")
    assert "payment was stopped" in reason["message"].lower()
    assert "do not retry" in reason["message"].lower()


def test_pay_10503_approve_simulate_resolve_and_enforce_idempotency(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10503"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    resolution_id = result["resolution"]["id"]
    assert result["status"] == "AWAITING_APPROVAL"
    assert result["resolution"]["action"] == "RETRY_PAYMENT"
    assert risk_policy_result(result)["retry_allowed"] is True

    key = "pytest-bankops-safe-retry-001"
    execute_url = f"/api/v1/resolutions/{resolution_id}/execute"
    assert client.post(execute_url, json={"idempotency_key": key}).status_code == 403
    approved = client.post(
        f"/api/v1/resolutions/{resolution_id}/approve",
        json={"approved": True, "comment": "Approve simulated retry in synthetic test."},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
    assert approved.json()["resolution"]["approved_by"] == "Morgan Chen"

    first = client.post(execute_url, json={"idempotency_key": key})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "RESOLVED"
    assert first.json()["execution_result"]["simulated"] is True

    second = client.post(execute_url, json={"idempotency_key": key})
    assert second.status_code == 200, second.text
    assert second.json()["execution_result"] == first.json()["execution_result"]
    events = client.get(f"/api/v1/investigations/{result['id']}/audit").json()
    assert sum(event["event_type"] == "SIMULATED_EXECUTION" for event in events) == 1
    different_key = client.post(execute_url, json={"idempotency_key": "different-key-then-reject"})
    assert different_key.status_code == 409


@pytest.mark.parametrize("payment_id", ["PAY-10482", "PAY-10491", "PAY-10503", "PAY-10490"])
def test_agent_outputs_validate_and_do_not_repeat_long_sentences(demo, payment_id):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": payment_id})
    assert response.status_code == 200, response.text
    case = wait_for_case(client, response.json()["id"])
    schemas = {
        "orchestrator_status": OrchestratorOutput,
        "investigation_facts": InvestigationOutput,
        "return_code_reference": IntelligenceOutput,
        "risk_policy": RiskOutput,
        "root_cause_diagnosis": RootCauseOutput,
        "resolution_action_plan": ResolutionOutput,
        "audit_record": AuditOutput,
    }
    output_by_agent = {}
    for run in case["agent_runs"]:
        output = run["output"]
        assert output and output.get("kind") in schemas, run["agent_name"]
        validated = schemas[output["kind"]].model_validate(output)
        assert validated.model_dump() == output
        output_by_agent[run["agent_name"]] = output
    assert len(output_by_agent) == 7

    def strings(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [part for child in value.values() for part in strings(child)]
        if isinstance(value, list):
            return [part for child in value for part in strings(child)]
        return []

    sentence_owners = {}
    for agent_name, output in output_by_agent.items():
        for field_value in strings(output):
            for sentence in re.split(r"(?<=[.!?])\s+", field_value):
                normalized = re.sub(r"\s+", " ", sentence).strip().lower()
                word_count = len(re.findall(r"\b[\w'-]+\b", normalized))
                if word_count >= 8:
                    sentence_owners.setdefault(normalized, set()).add(agent_name)
    repeated = {sentence: owners for sentence, owners in sentence_owners.items() if len(owners) > 1}
    assert not repeated, f"Repeated long sentences across agents: {repeated}"


def test_pay_10490_unverified_timeout_escalation_is_explicit_in_all_outputs(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10490"})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    assert result["status"] == "ESCALATED"
    assert result["resolution"]["action"] == "REQUEST_MORE_INVESTIGATION"

    risk_output = next(
        run["output"] for run in result["agent_runs"]
        if run["agent_name"] == "Risk & Policy Agent"
    )
    check = risk_output["policy_check"]
    check_codes = {
        item["reason_code"] for item in check["checks"] if item["reason_code"]
    }
    assert {"SETTLEMENT_UNKNOWN", "TIMEOUT_UNVERIFIED"} <= check_codes
    reasons = check["reasons"]
    by_code = {reason["code"]: reason["message"] for reason in reasons}
    assert "SETTLEMENT_UNKNOWN" in by_code
    assert "Settlement status is UNKNOWN" in by_code["SETTLEMENT_UNKNOWN"]
    assert "could create a duplicate payment" in by_code["SETTLEMENT_UNKNOWN"]
    assert "TIMEOUT_UNVERIFIED" in by_code
    assert "has not been verified" in by_code["TIMEOUT_UNVERIFIED"]

    status_evidence = next(
        item for item in result["evidence"] if item["label"] == "Payment processing status"
    )
    assert status_evidence["source"] == "/api/v1/payments/PAY-10490/status"
    status_values = json.loads(status_evidence["value"])
    assert status_values["settlement_status"] == "UNKNOWN"
    assert status_values["verified"] is False
    assert status_values["duplicate_reference"] is False
    assert status_values["retry_count"] == 0

    assert "unconfirmed" in result["root_cause"]["diagnosis"].lower()
    assert "unknown" in result["root_cause"]["diagnosis"].lower()
    assert any("settle" in question.lower() for question in result["root_cause"]["open_questions"])
    plan = result["resolution"]["action_plan"]
    assert any(
        "settlement status" in step["task"].lower()
        and "payment processor" in step["task"].lower()
        and "processor" in step["owner"].lower()
        for step in plan["next_steps"]
    )
    assert any("confirms non-settlement" in item.lower() for item in plan["recommendation_changes"])
    agent_runs = result["agent_runs"]
    audit_output = next(run["output"] for run in agent_runs if run["agent_name"] == "Audit Agent")
    assert audit_output["current_state"] == "ESCALATED"
    assert audit_output["execution_status"] == "NOT_EXECUTED"
    assert "SETTLEMENT_UNKNOWN" not in json.dumps(result["root_cause"])
    assert "Settlement status is UNKNOWN" not in json.dumps(plan)
    assert "Settlement status is UNKNOWN" not in json.dumps(audit_output)

    events = client.get(f"/api/v1/investigations/{result['id']}/audit").json()
    decision = next(event for event in events if event["event_type"] == "POLICY_DECISION")
    assert "SETTLEMENT_UNKNOWN" in {
        item["code"] for item in decision["details"]["reasons"]
    }
    assert "Settlement status is UNKNOWN" in json.dumps(decision["details"])


@pytest.mark.parametrize(
    ("payment_id", "reason_code", "expected_signal_reason"),
    [
        ("PAY-10488", "RISK_FRAUD_SIGNAL", "Unusual authorization pattern flagged for review"),
        ("PAY-10487", "RISK_COMPLIANCE_SIGNAL", "Synthetic sanctions screening review"),
    ],
)
def test_blocked_payment_escalation_cites_exact_risk_signal(
    demo, payment_id, reason_code, expected_signal_reason
):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": payment_id})
    assert response.status_code == 200, response.text
    result = wait_for_case(client, response.json()["id"])
    assert result["status"] == "ESCALATED"
    reasons = risk_policy_result(result)["reasons"]
    signal_reason = next(reason for reason in reasons if reason["code"] == reason_code)
    assert expected_signal_reason in signal_reason["message"]
    assert reason_code not in json.dumps(result["root_cause"])
    assert reason_code not in json.dumps(result["resolution"]["action_plan"])
    audit_output = next(run["output"] for run in result["agent_runs"] if run["agent_name"] == "Audit Agent")
    assert reason_code not in json.dumps(audit_output)
    assert expected_signal_reason not in json.dumps(result["root_cause"])
    assert expected_signal_reason not in json.dumps(result["resolution"]["action_plan"])
    assert expected_signal_reason not in json.dumps(audit_output)


def test_investigation_agent_fetches_all_required_evidence_with_partial_tool_selection():
    class FakeTools:
        payment_id = "PAY-TEST"
        account_id = None
        calls = []

        async def get_payment_details(self):
            self.calls.append("payment")
            self.account_id = "ACC-TEST"
            return {"id": self.payment_id, "account_id": self.account_id, "amount": 100,
                    "ach_type": "ACH_DEBIT", "return_code": "R01", "return_description": "Insufficient funds"}

        async def get_customer_profile(self):
            self.calls.append("customer")
            return {"name": "Synthetic Customer"}

        async def get_account_details(self):
            self.calls.append("account")
            return {"status": "ACTIVE"}

        async def get_account_balance(self):
            self.calls.append("balance")
            return {"ledger_balance": 500, "available_balance": 100, "pending_holds": 400}

        async def get_payment_status(self):
            self.calls.append("payment_status")
            return {
                "payment_id": self.payment_id,
                "settlement_status": "UNKNOWN",
                "verified": False,
                "duplicate_reference": False,
                "retry_count": 0,
            }

        async def get_risk_signals(self):
            self.calls.append("risk_signals")
            return []

        async def get_transaction_history(self):
            self.calls.append("transactions")
            return [{"id": "TX-1"}]

    tools = FakeTools()

    async def only_payment_selected(names):
        return ["get_payment_details"]

    import asyncio
    from bankops.agents import investigation as investigation_module
    original = investigation_module.choose_tools
    investigation_module.choose_tools = only_payment_selected
    try:
        output = asyncio.run(run_investigation_agent({}, tools))
    finally:
        investigation_module.choose_tools = original

    assert isinstance(output, InvestigationOutput)
    assert set(tools.calls) == {"payment", "payment_status", "customer", "account", "balance", "transactions", "risk_signals"}
    assert {item.label for item in output.evidence} >= {
        "ACH payment record", "Account balances and holds", "Account record",
        "Customer profile", "Transaction history", "Payment processing status",
        "Risk signals",
    }
    status_evidence = next(item for item in output.evidence if item.label == "Payment processing status")
    assert status_evidence.id == "EV-STATUS"
    assert status_evidence.source == "/api/v1/payments/PAY-TEST/status"
    status_values = json.loads(status_evidence.value)
    assert status_values["settlement_status"] == "UNKNOWN"
    assert status_values["verified"] is False
    assert len({item.id for item in output.evidence}) == len(output.evidence)


def test_audit_events_cover_each_state_transition_and_are_append_only(demo):
    client, Session = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10503"})
    result = wait_for_case(client, response.json()["id"])
    resolution_id = result["resolution"]["id"]
    client.post(
        f"/api/v1/resolutions/{resolution_id}/approve",
        json={"approved": True, "comment": "Approve for audit test."},
    )
    client.post(
        f"/api/v1/resolutions/{resolution_id}/execute",
        json={"idempotency_key": "pytest-audit-transition-001"},
    )
    events = client.get(f"/api/v1/investigations/{result['id']}/audit").json()
    state_changes = [event["details"] for event in events if event["event_type"] == "STATE_CHANGED"]
    assert [(e["from"], e["to"]) for e in state_changes] == [
        ("OPEN", "INVESTIGATING"),
        ("INVESTIGATING", "AWAITING_APPROVAL"),
        ("AWAITING_APPROVAL", "APPROVED"),
        ("APPROVED", "RESOLVED"),
    ]
    with Session() as db:
        event = db.scalar(select(AuditEvent).where(AuditEvent.investigation_id == result["id"]))
        db.delete(event)
        with pytest.raises(ValueError, match="append-only"):
            db.flush()
        db.rollback()


def test_reset_demo_clears_case_history_and_restores_original_payments(demo):
    client, Session = demo
    for payment_id in ("PAY-10482", "PAY-10491", "PAY-10503"):
        response = client.post("/api/v1/investigations", json={"payment_id": payment_id})
        assert response.status_code == 200, response.text
    assert client.post("/api/v1/demo/reset", json={"confirm": False}).status_code == 422
    reset = client.post("/api/v1/demo/reset", json={"confirm": True})
    assert reset.status_code == 200, reset.text
    assert reset.json()["payments_reset"] == 15
    assert reset.json()["cases_removed"] == 3

    payments = client.get("/api/v1/payments").json()
    assert len(payments) == len(PAYMENT_ROWS)
    assert all(payment["status"] == "OPEN" and payment["investigation_id"] is None for payment in payments)
    by_id = {payment["id"]: payment for payment in payments}
    assert by_id["PAY-10482"]["amount"] == 2500
    assert by_id["PAY-10482"]["return_code"] == "R01"
    assert by_id["PAY-10491"]["amount"] == 8200
    assert by_id["PAY-10491"]["return_code"] == "RESTRICTED"
    assert by_id["PAY-10503"]["amount"] == 3750
    assert by_id["PAY-10503"]["return_code"] == "TIMEOUT"
    assert_demo_tables_empty(Session)


def test_visitor_hourly_investigation_limit_blocks_the_11th_new_case(demo):
    client, Session = demo
    visitor = "203.0.113.10"
    for payment_id, *_ in PAYMENT_ROWS[:10]:
        response = client.post(
            "/api/v1/investigations",
            json={"payment_id": payment_id},
            headers={"X-Forwarded-For": visitor},
        )
        assert response.status_code == 200, response.text

    refused_payment = PAYMENT_ROWS[10][0]
    response = client.post(
        "/api/v1/investigations",
        json={"payment_id": refused_payment},
        headers={"X-Forwarded-For": visitor},
    )
    assert response.status_code == 429
    assert "10 investigations per hour" in response.json()["detail"]
    assert int(response.headers["Retry-After"]) > 0
    with Session() as db:
        assert db.scalar(select(Investigation).where(
            Investigation.payment_id == refused_payment
        )) is None


def test_batch_limits_apply_per_visitor_and_globally_across_demo_reset(demo):
    client, _ = demo
    visitor_a = "198.51.100.10"
    visitor_b = "198.51.100.20"
    first = client.post(
        "/api/v1/investigations/batch",
        headers={"X-Forwarded-For": f"{visitor_a}, 198.51.100.99"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["started"] == len(PAYMENT_ROWS)

    # Reset clears case data, not the public usage cooldowns.
    reset = client.post(
        "/api/v1/demo/reset",
        json={"confirm": True},
        headers={"X-Forwarded-For": visitor_a},
    )
    assert reset.status_code == 200, reset.text

    same_visitor = client.post(
        "/api/v1/investigations/batch",
        headers={"X-Forwarded-For": visitor_a},
    )
    assert same_visitor.status_code == 429
    assert "once every 30 minutes" in same_visitor.json()["detail"]
    assert int(same_visitor.headers["Retry-After"]) > 0

    other_visitor = client.post(
        "/api/v1/investigations/batch",
        headers={"X-Forwarded-For": visitor_b},
    )
    assert other_visitor.status_code == 429
    assert "shared 10-minute cooldown" in other_visitor.json()["detail"]
    assert int(other_visitor.headers["Retry-After"]) > 0
    dashboard = client.get(
        "/api/v1/dashboard", headers={"X-Forwarded-For": visitor_b}
    ).json()
    assert dashboard["batch_cooldown_remaining_seconds"] > 0


def test_reset_cooldown_returns_retry_after(demo):
    client, _ = demo
    visitor = "203.0.113.20"
    first = client.post(
        "/api/v1/demo/reset",
        json={"confirm": True},
        headers={"X-Forwarded-For": visitor},
    )
    assert first.status_code == 200, first.text

    second = client.post(
        "/api/v1/demo/reset",
        json={"confirm": True},
        headers={"X-Forwarded-For": visitor},
    )
    assert second.status_code == 429
    assert "once every 2 minutes" in second.json()["detail"]
    assert int(second.headers["Retry-After"]) > 0


def test_global_daily_investigation_cap_counts_across_visitors(demo, monkeypatch):
    client, Session = demo
    monkeypatch.setattr(demo_limits, "GLOBAL_DAILY_INVESTIGATION_LIMIT", 1)
    first = client.post(
        "/api/v1/investigations",
        json={"payment_id": "PAY-10482"},
        headers={"X-Forwarded-For": "203.0.113.30"},
    )
    assert first.status_code == 200, first.text

    refused_payment = "PAY-10489"
    second = client.post(
        "/api/v1/investigations",
        json={"payment_id": refused_payment},
        headers={"X-Forwarded-For": "203.0.113.31"},
    )
    assert second.status_code == 429
    assert "1 investigation has been started today" in second.json()["detail"]
    assert int(second.headers["Retry-After"]) > 0
    with Session() as db:
        assert db.scalar(select(Investigation).where(
            Investigation.payment_id == refused_payment
        )) is None


def test_limit_refusal_creates_no_investigation_or_audit_rows(demo, monkeypatch):
    client, Session = demo
    monkeypatch.setattr(demo_limits, "GLOBAL_DAILY_INVESTIGATION_LIMIT", 0)
    response = client.post(
        "/api/v1/investigations",
        json={"payment_id": "PAY-10482"},
        headers={"X-Forwarded-For": "203.0.113.40"},
    )
    assert response.status_code == 429
    assert response.json()["detail"]
    assert int(response.headers["Retry-After"]) > 0
    assert_demo_tables_empty(Session)


def test_forwarded_client_ips_have_separate_single_case_limits(demo, monkeypatch):
    client, _ = demo
    monkeypatch.setattr(demo_limits, "VISITOR_INVESTIGATIONS_PER_HOUR", 1)
    visitor_a = "192.0.2.10"
    visitor_b = "192.0.2.20"

    first_a = client.post(
        "/api/v1/investigations", json={"payment_id": "PAY-10482"},
        headers={"X-Forwarded-For": f"{visitor_a}, 192.0.2.99"},
    )
    first_b = client.post(
        "/api/v1/investigations", json={"payment_id": "PAY-10491"},
        headers={"X-Forwarded-For": visitor_b},
    )
    assert first_a.status_code == first_b.status_code == 200

    second_a = client.post(
        "/api/v1/investigations", json={"payment_id": "PAY-10483"},
        headers={"X-Forwarded-For": visitor_a},
    )
    assert second_a.status_code == 429
    assert "1 investigation per hour" in second_a.json()["detail"]


def test_reset_cancels_single_slow_investigation_without_late_writes(demo, monkeypatch):
    client, Session = demo
    from bankops.agents import investigation as investigation_module

    entered = threading.Event()
    late_result_returned = threading.Event()

    async def slow_model(names):
        entered.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            # Model the provider finishing despite cancellation being requested.
            await asyncio.sleep(0.2)
            late_result_returned.set()
            return ["get_payment_details"]

    monkeypatch.setattr(investigation_module, "choose_tools", slow_model)
    started = client.post("/api/v1/investigations", json={"payment_id": "PAY-10482"})
    assert started.status_code == 200, started.text
    assert entered.wait(2), "slow stub was never entered"

    before = time.monotonic()
    reset = client.post("/api/v1/demo/reset", json={"confirm": True})
    elapsed = time.monotonic() - before
    assert reset.status_code == 200, reset.text
    assert elapsed < 1.0, f"reset waited {elapsed:.2f}s for a slow agent"
    assert late_result_returned.wait(2), "the deliberately late model result did not return"
    time.sleep(0.05)

    payments = client.get("/api/v1/payments").json()
    assert len(payments) == len(PAYMENT_ROWS)
    assert all(p["status"] == "OPEN" and p["investigation_id"] is None for p in payments)
    assert_demo_tables_empty(Session)


def test_reset_cancels_slow_investigate_all_batch_without_late_writes(demo, monkeypatch):
    client, Session = demo
    from bankops.agents import investigation as investigation_module

    lock = threading.Lock()
    entered = 0
    both_entered = threading.Event()
    late_returns = 0
    all_late_returns = threading.Event()

    async def slow_model(names):
        nonlocal entered, late_returns
        with lock:
            entered += 1
            if entered >= 2:
                both_entered.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await asyncio.sleep(0.2)
            with lock:
                late_returns += 1
                if late_returns >= 2:
                    all_late_returns.set()
            return ["get_payment_details"]

    monkeypatch.setattr(investigation_module, "choose_tools", slow_model)
    batch = client.post("/api/v1/investigations/batch")
    assert batch.status_code == 200, batch.text
    assert batch.json()["started"] == len(PAYMENT_ROWS)
    assert both_entered.wait(2), "batch did not start two investigations concurrently"

    before = time.monotonic()
    reset = client.post("/api/v1/demo/reset", json={"confirm": True})
    elapsed = time.monotonic() - before
    assert reset.status_code == 200, reset.text
    assert elapsed < 1.0, f"batch reset waited {elapsed:.2f}s for slow agents"
    assert all_late_returns.wait(2), "cancelled batch model calls did not return late"
    time.sleep(0.05)

    payments = client.get("/api/v1/payments").json()
    assert len(payments) == len(PAYMENT_ROWS)
    assert all(p["status"] == "OPEN" and p["investigation_id"] is None for p in payments)
    assert_demo_tables_empty(Session)


def test_two_investigations_run_at_the_same_time(demo, monkeypatch):
    client, _ = demo
    from bankops.agents import investigation as investigation_module

    lock = threading.Lock()
    active = 0
    maximum_active = 0
    both_entered = threading.Event()

    async def slow_model(names):
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
            if active >= 2:
                both_entered.set()
        try:
            await asyncio.sleep(0.2)
        finally:
            with lock:
                active -= 1
        return ["get_payment_details"]

    monkeypatch.setattr(investigation_module, "choose_tools", slow_model)
    first = client.post("/api/v1/investigations", json={"payment_id": "PAY-10482"})
    second = client.post("/api/v1/investigations", json={"payment_id": "PAY-10491"})
    assert first.status_code == second.status_code == 200
    assert both_entered.wait(2), "investigations were serialized instead of running concurrently"

    for response in (first, second):
        result = wait_for_case(client, response.json()["id"])
        assert result["status"] in {"AWAITING_APPROVAL", "ESCALATED"}
    assert maximum_active >= 2
