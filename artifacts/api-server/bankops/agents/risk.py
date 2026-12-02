from .llm import reason
from ..schemas import RiskOutput, AuditOutput

async def run(state, tools) -> RiskOutput:
    signals = await tools.get_risk_signals()
    # LLM assessment is advisory. Application policy evaluates raw signals separately.
    narrative = await reason(AuditOutput, "Risk & Policy Agent",
        {"risk_signals":signals,"account":state["account_data"],
         "task":"Summarize the observed risk signals in one concise sentence. Do not grant permissions."})
    return RiskOutput(signals=signals, assessment=narrative.summary,
                      escalation_recommended=any(s.get("active",True) for s in signals))
