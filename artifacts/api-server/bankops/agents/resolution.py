from .llm import reason
from ..schemas import ResolutionOutput

async def run(state, tools) -> ResolutionOutput:
    allowed = state["risk_assessment"]["permitted_action"]
    result = await reason(ResolutionOutput, "Resolution Agent",{
        "root_cause":state["root_cause"],"evidence":state["evidence"],
        "policy":state["risk_assessment"]["policy_check"],
        "permitted_action":allowed,
        "instructions":f"The deterministic policy permits exactly {allowed}. Return that action and explain it. Human approval and a separate simulated execution are mandatory. Never bypass restrictions."})
    if result.action != allowed:
        raise ValueError("Resolution agent contradicted deterministic policy; no action permitted")
    return result
