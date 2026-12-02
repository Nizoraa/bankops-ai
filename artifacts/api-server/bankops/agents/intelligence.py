from ..reference import REFERENCE
from ..schemas import IntelligenceOutput

async def run(state, tools) -> IntelligenceOutput:
    code = state["payment_data"]["return_code"]
    meaning, handling, retry = REFERENCE.get(code, ("Unknown exception","Request more investigation.",False))
    return IntelligenceOutput(code=code,meaning=meaning,handling=handling,retry_candidate=retry)
