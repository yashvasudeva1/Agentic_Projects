"""Typed Pydantic contracts for LangGraph nodes and DashboardPayload API responses."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

from backend.core.config import INTERNAL_ANALYSIS_GOAL

GlobalStatus = Literal["ok", "partial", "error"]
WidgetStatus = Literal["ok", "error", "skipped"]
VerificationStatus = Literal["verified", "warning", "failed"]
SemanticType = Literal["numeric", "categorical", "datetime", "boolean", "text"]
EngineType = Literal["duckdb_sql", "pandas", "polars"]
ChartType = Literal["line", "bar", "scatter", "histogram", "box", "pie", "heatmap"]
NodeName = Literal["profiler", "planner", "analytics", "verifier", "viz_spec", "narrative"]


class ColumnProfile(BaseModel):
    name: str
    dtype: str
    semantic_type: SemanticType
    unit: Optional[str] = None
    null_count: int = Field(ge=0)
    null_pct: float = Field(ge=0.0, le=100.0)
    cardinality: int = Field(ge=0)
    sample_values: list[Any] = Field(default_factory=list)
    min_val: Optional[Any] = None
    max_val: Optional[Any] = None
    mean_val: Optional[float] = None
    median_val: Optional[float] = None
    std_val: Optional[float] = None
    q25_val: Optional[float] = None
    q75_val: Optional[float] = None
    p05_val: Optional[float] = None
    p95_val: Optional[float] = None
    zero_pct: Optional[float] = None
    outlier_count: int = Field(default=0, ge=0)
    outlier_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class CorrelationPair(BaseModel):
    col_a: str
    col_b: str
    pearson_r: float


def is_restated(pair: CorrelationPair) -> bool:
    """|r| this close to 1 is one quantity twice (a total and its component, two units), not a finding."""
    return abs(pair.pearson_r) >= 0.995


def plain_name(column: str) -> str:
    """'temperature_2m_max (°C)' -> 'temperature max': a column name as a person would say it."""
    words = column.split(" (")[0].replace("_", " ").split()
    return " ".join(w for w in words if not (w[:-1].isdigit() and w.endswith("m"))) or column


class DataProfile(BaseModel):
    dataset_name: str
    file_format: Literal["csv", "parquet"]
    engine_used: Literal["polars", "pandas"] = "polars"
    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    columns: list[ColumnProfile]
    date_range: Optional[dict[str, str]] = None
    top_correlations: list[CorrelationPair] = Field(default_factory=list)
    quality_warnings: list[str] = Field(default_factory=list)


class PlannedTask(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=140)
    kind: Literal["kpi", "chart"]
    objective: str = Field(min_length=1)
    engine: EngineType = "duckdb_sql"
    chart_type: Optional[ChartType] = None
    target_columns: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    sql_hint: Optional[str] = None
    pandas_hint: Optional[str] = None
    polars_hint: Optional[str] = None
    expected_unit: Optional[str] = None

    @field_validator("title", mode="before")
    @classmethod
    def shorten_title(cls, v: Any) -> Any:
        # long column names are normal (survey exports); don't fail the whole run over a label
        return v[:137] + "..." if isinstance(v, str) and len(v) > 140 else v

    @model_validator(mode="after")
    def validate_chart_has_type(self) -> "PlannedTask":
        if self.kind == "chart" and self.chart_type is None:
            self.chart_type = "bar"
        return self


class AnalysisPlan(BaseModel):
    goal: str = INTERNAL_ANALYSIS_GOAL
    planning_mode: Literal["llm", "deterministic"] = "deterministic"
    tasks: list[PlannedTask] = Field(min_length=3, max_length=40)
    rationale: str = ""

    @model_validator(mode="after")
    def validate_dag(self) -> "AnalysisPlan":
        ids = {t.task_id for t in self.tasks}
        if len(ids) != len(self.tasks):
            raise ValueError("Duplicate task_id found in AnalysisPlan")

        deps = {t.task_id: list(t.depends_on) for t in self.tasks}
        for tid, dep_list in deps.items():
            for d in dep_list:
                if d not in ids:
                    raise ValueError(f"Task '{tid}' depends on unknown task '{d}'")
                if d == tid:
                    raise ValueError(f"Task '{tid}' cannot depend on itself")

        in_deg = {tid: len(dep_list) for tid, dep_list in deps.items()}
        queue = [tid for tid, deg in in_deg.items() if deg == 0]
        visited = 0
        while queue:
            curr = queue.pop(0)
            visited += 1
            for tid, dep_list in deps.items():
                if curr in dep_list:
                    in_deg[tid] -= 1
                    if in_deg[tid] == 0:
                        queue.append(tid)
        if visited != len(self.tasks):
            raise ValueError("Cycle detected in AnalysisPlan task DAG")
        return self


class TaskExecutionResult(BaseModel):
    task_id: str
    title: str
    kind: Literal["kpi", "chart"]
    engine: EngineType
    query_or_code: str
    status: WidgetStatus
    row_count: int = Field(default=0, ge=0)
    columns: list[str] = Field(default_factory=list)
    records: list[dict[str, Any]] = Field(default_factory=list)
    kpi_value: Optional[float | int | str] = None
    kpi_formatted: Optional[str] = None
    kpi_delta: Optional[str] = None
    unit: Optional[str] = None
    latency_ms: float = Field(default=0.0, ge=0.0)
    error_message: Optional[str] = None


class VerificationIssue(BaseModel):
    task_id: str
    check_name: str
    severity: Literal["error", "warning"]
    message: str
    repair_hint: Optional[str] = None


class VerificationReport(BaseModel):
    passed: bool
    retry_needed: bool
    issues: list[VerificationIssue] = Field(default_factory=list)
    verified_task_ids: list[str] = Field(default_factory=list)
    failed_task_ids: list[str] = Field(default_factory=list)


class KPICard(BaseModel):
    id: str
    label: str
    value: Optional[float | int | str] = None
    formatted_value: str = "N/A"
    delta: Optional[str] = None
    unit: Optional[str] = None
    status: WidgetStatus
    source_query: str
    engine: EngineType = "duckdb_sql"
    row_count: int = Field(default=0, ge=0)
    verification_status: VerificationStatus = "verified"
    error_message: Optional[str] = None


class ChartWidget(BaseModel):
    id: str
    title: str
    chart_type: str
    group: str = "Overview"
    description: str = ""
    spec_json: Optional[dict[str, Any]] = None
    status: WidgetStatus
    source_query: str
    engine: EngineType = "duckdb_sql"
    row_count: int = Field(default=0, ge=0)
    verification_status: VerificationStatus = "verified"
    error_message: Optional[str] = None


class InsightsPayload(BaseModel):
    executive_summary: str
    key_drivers: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    follow_up_queries: list[str] = Field(default_factory=list)
    synthesis_mode: Literal["llm", "deterministic"] = "deterministic"


class NodeTrace(BaseModel):
    node: NodeName
    status: Literal["completed", "failed", "retried"]
    latency_ms: float = Field(ge=0.0)
    detail: str = ""


class QueryTrace(BaseModel):
    task_id: str
    engine: EngineType
    code: str
    row_count: int = Field(ge=0)
    latency_ms: float = Field(ge=0.0)
    attempt: int = Field(ge=1)
    status: WidgetStatus
    error_message: Optional[str] = None


class ProvenancePayload(BaseModel):
    retry_count: int = Field(default=0, ge=0)
    max_retries: int = Field(default=2, ge=0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    node_traces: list[NodeTrace] = Field(default_factory=list)
    queries: list[QueryTrace] = Field(default_factory=list)
    verification_issues: list[VerificationIssue] = Field(default_factory=list)


class DashboardPayload(BaseModel):
    schema_version: str = "1.1.0"
    run_id: str
    dataset_name: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    global_status: GlobalStatus
    profile: DataProfile
    kpis: list[KPICard] = Field(default_factory=list)
    charts: list[ChartWidget] = Field(default_factory=list)
    insights: InsightsPayload
    provenance: ProvenancePayload


class DatasetUploadResponse(BaseModel):
    dataset_id: str
    dataset_name: str
    file_format: Literal["csv", "parquet"]
    size_bytes: int


class AnalyzeRequest(BaseModel):
    dataset_id: str
    focus: Optional[str] = Field(default=None, max_length=120)
    use_llm: Optional[bool] = None
