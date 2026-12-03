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
    headline = (
        f"Policy review recorded: {passed} passed, {failed} failed; "
        f"retry {'eligible after approval' if check.retry_allowed else 'not eligible'}."
    )
    return RiskOutput(
        kind="risk_policy",
        headline=headline,
        signal_evidence_ids=["EV-RISK-SIGNALS"],
        policy_check=check,
        permitted_action=allowed_action,
    )
