"""Checkpointed LangGraph state machine orchestrating the 6 deterministic analysis nodes."""

from __future__ import annotations

import time
import uuid
from typing import Callable, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.agents.analytics import analytics_node
from backend.agents.narrative import narrative_node
from backend.agents.planner import planner_node
from backend.agents.profiler import profiler_node
from backend.agents.verifier import verifier_node
from backend.agents.viz_spec import viz_spec_node
from backend.core.config import INTERNAL_ANALYSIS_GOAL
from backend.core.schemas import DashboardPayload, NodeName
from backend.core.state import AnalysisGraphState


def _route_after_verifier(state: AnalysisGraphState) -> Literal["analytics", "viz_spec"]:
    verification = state.get("verification")
    if verification and verification.retry_needed:
        return "analytics"
    return "viz_spec"


def build_analysis_graph(checkpointer: MemorySaver | None = None):
    """Compile the strict checkpointed LangGraph StateGraph."""
    builder = StateGraph(AnalysisGraphState)
    builder.add_node("profiler", profiler_node)
    builder.add_node("planner", planner_node)
    builder.add_node("analytics", analytics_node)
    builder.add_node("verifier", verifier_node)
    builder.add_node("viz_spec", viz_spec_node)
    builder.add_node("narrative", narrative_node)

    builder.add_edge(START, "profiler")
    builder.add_edge("profiler", "planner")
    builder.add_edge("planner", "analytics")
    builder.add_edge("analytics", "verifier")
    builder.add_conditional_edges(
        "verifier",
        _route_after_verifier,
        {
            "analytics": "analytics",
            "viz_spec": "viz_spec",
        },
    )
    builder.add_edge("viz_spec", "narrative")
    builder.add_edge("narrative", END)

    memory = checkpointer or MemorySaver()
    return builder.compile(checkpointer=memory)


def run_analysis_pipeline(
    dataset_path: str,
    dataset_name: str,
    goal: str = INTERNAL_ANALYSIS_GOAL,
    run_id: str | None = None,
    use_llm: bool | None = None,
    on_node_update: Callable[[NodeName, AnalysisGraphState], None] | None = None,
    compiled_graph=None,
) -> DashboardPayload:
    """Execute the checkpointed analysis pipeline synchronously with optional per-node progress callback."""
    rid = run_id or uuid.uuid4().hex[:12]
    graph = compiled_graph or build_analysis_graph()

    initial_state: AnalysisGraphState = {
        "run_id": rid,
        "dataset_path": dataset_path,
        "dataset_name": dataset_name,
        "goal": goal or INTERNAL_ANALYSIS_GOAL,
        "started_at_perf": time.perf_counter(),
        "node_traces": [],
        "query_traces": [],
        "retry_count": 0,
    }
    if use_llm is not None:
        initial_state["use_llm"] = use_llm

    config = {"configurable": {"thread_id": rid}}

    if on_node_update is not None:
        for update in graph.stream(initial_state, config=config, stream_mode="updates"):
            for node_name, node_state in update.items():
                if node_name in {"profiler", "planner", "analytics", "verifier", "viz_spec", "narrative"}:
                    on_node_update(node_name, node_state)  # type: ignore[arg-type]
        final_snapshot = graph.get_state(config)
        return final_snapshot.values["dashboard"]

    final_state = graph.invoke(initial_state, config=config)
    return final_state["dashboard"]
