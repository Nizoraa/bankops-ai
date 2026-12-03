"""Pure supervisor graph: no database access and no financial permission logic."""
from langgraph.graph import StateGraph, START, END
from ..schemas import InvestigationState, OrchestratorOutput
from . import investigation, intelligence, risk, root_cause, resolution, audit

STEPS = [
    ("Investigation Agent", investigation.run),
    ("Payment Intelligence Agent", intelligence.run),
    ("Risk & Policy Agent", risk.run),
    ("Root Cause Agent", root_cause.run),
    ("Resolution Agent", resolution.run),
    ("Audit Agent", audit.run),
]

def build_graph(instrument):
    """Application supplies an audited runner; the supervisor only sequences nodes."""
    graph = StateGraph(InvestigationState)
    for name, specialist in STEPS:
        graph.add_node(name, instrument(name, specialist))
    graph.add_edge(START, STEPS[0][0])
    for (a, _), (b, _) in zip(STEPS, STEPS[1:]):
        graph.add_edge(a, b)
    graph.add_edge(STEPS[-1][0], END)
    return graph.compile()

def completion(state: InvestigationState) -> OrchestratorOutput:
    # Action was already constrained by deterministic policy, not this supervisor.
    escalated = state["resolution_recommendation"]["action"] in {"ESCALATE", "REQUEST_MORE_INVESTIGATION"}
    return OrchestratorOutput(
        kind="orchestrator_status",
        current_status="ESCALATED" if escalated else "AWAITING_APPROVAL",
        approval_status="NOT_PERMITTED" if escalated else "PENDING",
        summary="Escalated for specialist review; execution blocked." if escalated
                else "Investigation complete. Paused for explicit analyst approval.",
    )
