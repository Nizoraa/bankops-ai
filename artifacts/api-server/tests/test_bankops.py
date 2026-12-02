import pytest
from sqlalchemy import select

from bankops.models import AuditEvent, Payment, Investigation, AgentRun, Finding, Resolution, Approval
from bankops.policy import evaluate, permitted_action
from bankops.schemas import InvestigationOutput
from bankops.agents.investigation import run as run_investigation_agent
from bankops.seed import PAYMENT_ROWS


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
    assert any("No override permitted" in reason for reason in check.reasons)


def test_pay_10482_insufficient_funds_awaits_approval_and_never_retries(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10482"})
    assert response.status_code == 200, response.text
    result = client.get(f"/api/v1/investigations/{response.json()['id']}").json()
    assert result["status"] == "AWAITING_APPROVAL"
    assert result["root_cause"]["classification"] == "INSUFFICIENT_FUNDS"
    assert result["resolution"]["action"] == "CUSTOMER_NOTIFICATION"
    assert result["resolution"]["policy_check"]["retry_allowed"] is False
    assert result["approval_status"] == "PENDING"
    assert client.post(
        f"/api/v1/resolutions/{result['resolution']['id']}/execute",
        json={"idempotency_key": "must-not-run-before-approval"},
    ).status_code == 403


def test_pay_10491_escalates_and_refuses_approval(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10491"})
    assert response.status_code == 200, response.text
    result = client.get(f"/api/v1/investigations/{response.json()['id']}").json()
    assert result["status"] == "ESCALATED"
    assert result["resolution"]["action"] == "ESCALATE"
    assert result["resolution"]["policy_check"]["allowed"] is False
    assert result["approval_status"] == "NOT_PERMITTED"
    assert client.post(
        f"/api/v1/resolutions/{result['resolution']['id']}/approve",
        json={"approved": True, "comment": "Attempt to override"},
    ).status_code == 409


def test_pay_10503_approve_simulate_resolve_and_enforce_idempotency(demo):
    client, _ = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10503"})
    assert response.status_code == 200, response.text
    result = client.get(f"/api/v1/investigations/{response.json()['id']}").json()
    resolution_id = result["resolution"]["id"]
    assert result["status"] == "AWAITING_APPROVAL"
    assert result["resolution"]["action"] == "RETRY_PAYMENT"
    assert result["resolution"]["policy_check"]["retry_allowed"] is True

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
    assert set(tools.calls) == {"payment", "customer", "account", "balance", "transactions"}
    assert {item.label for item in output.evidence} >= {
        "ACH exception", "Available balance", "Ledger balance", "Pending holds",
        "Account status", "Customer", "Transaction history",
    }


def test_audit_events_cover_each_state_transition_and_are_append_only(demo):
    client, Session = demo
    response = client.post("/api/v1/investigations", json={"payment_id": "PAY-10503"})
    result = client.get(f"/api/v1/investigations/{response.json()['id']}").json()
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
    with Session() as db:
        assert db.scalar(select(Investigation.id).limit(1)) is None
        assert db.scalar(select(AgentRun.id).limit(1)) is None
        assert db.scalar(select(Finding.id).limit(1)) is None
        assert db.scalar(select(Resolution.id).limit(1)) is None
        assert db.scalar(select(Approval.id).limit(1)) is None
        assert db.scalar(select(AuditEvent.id).limit(1)) is None
