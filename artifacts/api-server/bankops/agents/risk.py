from ..policy import evaluate, permitted_action
from ..schemas import RiskOutput


async def run(state, tools) -> RiskOutput:
    """Apply deterministic policy to the source-referenced facts already collected."""
    check = evaluate(
        state["payment_data"],
        state["account_data"],
        state["risk_signals"],
        state["payment_status"],
    )
    allowed_action = permitted_action(state["payment_data"], check)
    passed = sum(item.passed for item in check.checks)
    failed = len(check.checks) - passed
    rule = check.handling_rule
    headline = (
        f"Policy checks: {passed} passed, {failed} failed. "
        f"Handling rule {rule.code} routes to {rule.action}."
    )
    return RiskOutput(
        kind="risk_policy",
        headline=headline,
        signal_evidence_ids=["EV-RISK-SIGNALS"],
        policy_check=check,
        permitted_action=allowed_action,
    )
