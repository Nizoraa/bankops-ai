from .llm import reason
from ..schemas import RootCauseOutput

async def run(state, tools) -> RootCauseOutput:
    return await reason(RootCauseOutput, "Root Cause Agent", {
        "payment":state["payment_data"],"account":state["account_data"],
        "evidence":state["evidence"],"intelligence":state["payment_intelligence"],
        "risk":state["risk_assessment"],
        "instructions":"Classify underlying cause with calibrated confidence. R01 is INSUFFICIENT_FUNDS regardless of ledger balance; pending holds reduce available funds. R02 ACCOUNT_CLOSED; R03/R04 INVALID_ACCOUNT_INFO; R08/R29 AUTHORIZATION_ISSUE; verified timeout PROCESSING_ERROR; duplicate DUPLICATE_PAYMENT; restricted account ACCOUNT_RESTRICTION. Explain concrete evidence, alternatives, and flag human review. Never recommend retry here."})
