"""Typed LangGraph state definition for the deterministic analysis pipeline."""

from __future__ import annotations

from typing import TypedDict

from backend.core.schemas import (
    AnalysisPlan,
    ChartWidget,
    DashboardPayload,
    DataProfile,
    InsightsPayload,
    KPICard,
    NodeTrace,
    QueryTrace,
    TaskExecutionResult,
    VerificationReport,
)


class AnalysisGraphState(TypedDict, total=False):
    run_id: str
    dataset_path: str
    dataset_name: str
    goal: str
    use_llm: bool
    started_at_perf: float
    profile: DataProfile
    plan: AnalysisPlan
    analytics_results: dict[str, TaskExecutionResult]
    verification: VerificationReport
    retry_count: int
    repair_instructions: dict[str, str]
    kpis: list[KPICard]
    charts: list[ChartWidget]
    insights: InsightsPayload
    node_traces: list[NodeTrace]
    query_traces: list[QueryTrace]
    dashboard: DashboardPayload
