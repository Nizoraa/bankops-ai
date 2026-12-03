from ..reference import REFERENCE
from ..schemas import IntelligenceOutput

async def run(state, tools) -> IntelligenceOutput:
    code = state["payment_data"]["return_code"]
    definition, handling, retry = REFERENCE.get(
        code, ("Unknown exception", "Request more investigation.", False)
    )
    return IntelligenceOutput(
        kind="return_code_reference",
        headline=f"ACH return-code reference lookup completed for {code}.",
        lookup_type="ACH_RETURN_CODE_REFERENCE",
        code=code,
        definition=definition,
        standard_handling=handling,
        retry_candidate=retry,
    )
