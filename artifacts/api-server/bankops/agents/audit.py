from .llm import reason
from ..schemas import AuditOutput

async def run(state, tools) -> AuditOutput:
    return await reason(AuditOutput, "Audit Agent",{
        "payment":state["payment_data"]["id"],"root_cause":state["root_cause"],
        "recommendation":state["resolution_recommendation"],"policy":state["risk_assessment"]["policy_check"],
        "audit_events":state.get("audit_events",[]),
        "instructions":"Write a concise readable investigation summary. State that the case is synthetic, whether blocked/escalated or awaiting approval, and that no execution has occurred. This summary is not the underlying immutable audit log."})
