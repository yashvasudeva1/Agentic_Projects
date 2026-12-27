"""Analytics Node: executes deterministic DuckDB SQL, Polars, and Pandas tasks inside the restricted sandbox."""

from __future__ import annotations

import math
import time
from typing import Any

from backend.agents.profiler import load_dataset
from backend.core.config import get_settings
from backend.core.sandbox import (
    execute_duckdb_sql,
    execute_pandas_snippet,
    execute_polars_snippet,
)
from backend.core.schemas import (
    AnalysisPlan,
    DataProfile,
    EngineType,
    NodeTrace,
    PlannedTask,
    QueryTrace,
    TaskExecutionResult,
)
from backend.core.state import AnalysisGraphState


def _topological_order(plan: AnalysisPlan) -> list[PlannedTask]:
    by_id = {t.task_id: t for t in plan.tasks}
    in_deg = {t.task_id: len(t.depends_on) for t in plan.tasks}
    queue = [t.task_id for t in plan.tasks if in_deg[t.task_id] == 0]
    ordered: list[PlannedTask] = []
    while queue:
        tid = queue.pop(0)
        ordered.append(by_id[tid])
        for t in plan.tasks:
            if tid in t.depends_on:
                in_deg[t.task_id] -= 1
                if in_deg[t.task_id] == 0:
                    queue.append(t.task_id)
    return ordered


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _format_kpi(value: Any, unit: str | None) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return "N/A"
        formatted = f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"
        if unit == "%":
            return f"{formatted}%"
        return f"{formatted} {unit}".strip() if unit else formatted
    return f"{value} {unit}".strip() if unit else str(value)


def _repair_task_query(task: PlannedTask, repair_hint: str, profile: DataProfile) -> tuple[EngineType, str]:
    """Deterministically repair failed SQL, Polars, or Pandas queries based on Verifier feedback."""
    if task.engine == "polars":
        code = task.polars_hint or ""
        if "empty" in repair_hint.lower() and task.target_columns:
            col = task.target_columns[0]
            return "polars", (
                f"s = df.select(pl.col({col!r}).cast(pl.Float64, strict=False)).drop_nulls()\n"
                f"result = s.head(500)"
            )
        return "polars", code

    if task.engine == "pandas":
        code = task.pandas_hint or ""
        if "empty" in repair_hint.lower() and task.target_columns:
            col = task.target_columns[0]
            return "pandas", (
                f"s = pd.to_numeric(df[{col!r}], errors='coerce').dropna()\n"
                f"result = pd.DataFrame({{{col!r}: s.head(500)}})"
            )
        return "pandas", code

    sql = task.sql_hint or ""
    if ("empty" in repair_hint.lower() or "null" in repair_hint.lower()) and task.target_columns:
        col_q = _quote_ident(task.target_columns[0])
        if task.kind == "kpi":
            return "duckdb_sql", f"SELECT COUNT(*) AS value FROM dataset WHERE {col_q} IS NOT NULL"
        return "duckdb_sql", (
            f"SELECT CAST({col_q} AS VARCHAR) AS category, COUNT(*) AS record_count "
            f"FROM dataset WHERE {col_q} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12"
        )
    if "ungrouped" in repair_hint.lower() and "LIMIT" not in sql.upper():
        return "duckdb_sql", f"{sql.rstrip(';')} LIMIT 1000"
    if "division" in repair_hint.lower() and task.target_columns:
        col_q = _quote_ident(task.target_columns[0])
        return "duckdb_sql", (
            f"SELECT ROUND(AVG(CAST({col_q} AS DOUBLE)), 2) AS value "
            f"FROM dataset WHERE {col_q} IS NOT NULL"
        )
    return "duckdb_sql", sql


def _default_query_for_task(task: PlannedTask, profile: DataProfile) -> tuple[EngineType, str]:
    if task.engine == "polars" and task.polars_hint:
        return "polars", task.polars_hint
    if task.engine == "pandas" and task.pandas_hint:
        return "pandas", task.pandas_hint
    if task.sql_hint:
        return "duckdb_sql", task.sql_hint

    cols = [c for c in task.target_columns if any(pc.name == c for pc in profile.columns)]
    if not cols and profile.columns:
        cols = [profile.columns[0].name]
    if not cols:
        return "duckdb_sql", "SELECT COUNT(*) AS value FROM dataset"
    c_q = _quote_ident(cols[0])
    if task.kind == "kpi":
        return "duckdb_sql", f"SELECT COUNT({c_q}) AS value FROM dataset"
    return "duckdb_sql", (
        f"SELECT CAST({c_q} AS VARCHAR) AS category, COUNT(*) AS count "
        f"FROM dataset WHERE {c_q} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 15"
    )


def _extract_kpi_fields(records: list[dict[str, Any]], unit: str | None) -> tuple[Any, str, str | None]:
    if not records:
        return None, "N/A", None
    first = records[0]
    val = first.get("value")
    if val is None and first:
        val = next(iter(first.values()))
    delta_parts: list[str] = []
    if first.get("median_val") is not None:
        delta_parts.append(f"Median: {first['median_val']}")
    if first.get("min_val") is not None and first.get("max_val") is not None:
        delta_parts.append(f"Range: {first['min_val']}–{first['max_val']}")
    if first.get("p95_val") is not None:
        delta_parts.append(f"P95: {first['p95_val']}")
    if first.get("iqr_val") is not None:
        delta_parts.append(f"IQR: {first['iqr_val']}")
    if first.get("outlier_pct") is not None:
        delta_parts.append(f"Outliers: {first['outlier_pct']}%")
    if first.get("std_val") is not None and not delta_parts:
        delta_parts.append(f"Std dev: {first['std_val']}")
    if first.get("rows") is not None and first.get("cols") is not None:
        delta_parts.append(f"{first['rows']:,} rows × {first['cols']} cols")
    delta = first.get("detail") or (" · ".join(delta_parts[:3]) if delta_parts else None)
    return val, _format_kpi(val, unit), delta


def analytics_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Sandboxed Analytics Node."""
    t0 = time.perf_counter()
    settings = get_settings()
    plan = state["plan"]
    profile = state["profile"]
    retry_count = state.get("retry_count", 0)
    repair_instructions = state.get("repair_instructions", {})
    existing_results = dict(state.get("analytics_results", {}))
    query_traces = list(state.get("query_traces", []))

    table, _ = load_dataset(state["dataset_path"])
    ordered_tasks = _topological_order(plan)

    for task in ordered_tasks:
        if retry_count > 0 and task.task_id not in repair_instructions and task.task_id in existing_results:
            continue

        if task.task_id in repair_instructions:
            engine, code = _repair_task_query(task, repair_instructions[task.task_id], profile)
        else:
            engine, code = _default_query_for_task(task, profile)

        attempt = retry_count + 1
        try:
            if engine == "polars":
                res = execute_polars_snippet(
                    table,
                    code,
                    timeout_seconds=settings.sandbox_timeout_seconds,
                    max_rows=settings.sandbox_max_rows,
                )
            elif engine == "pandas":
                res = execute_pandas_snippet(
                    table,
                    code,
                    timeout_seconds=settings.sandbox_timeout_seconds,
                    max_rows=settings.sandbox_max_rows,
                )
            else:
                res = execute_duckdb_sql(
                    table,
                    code,
                    timeout_seconds=settings.sandbox_timeout_seconds,
                    max_rows=settings.sandbox_max_rows,
                )

            kpi_val, kpi_fmt, kpi_delta = (None, None, None)
            if task.kind == "kpi":
                kpi_val, kpi_fmt, kpi_delta = _extract_kpi_fields(res.records, task.expected_unit)

            exec_result = TaskExecutionResult(
                task_id=task.task_id,
                title=task.title,
                kind=task.kind,
                engine=engine,
                query_or_code=code,
                status="ok",
                row_count=res.row_count,
                columns=res.columns,
                records=res.records,
                kpi_value=kpi_val,
                kpi_formatted=kpi_fmt,
                kpi_delta=kpi_delta,
                unit=task.expected_unit,
                latency_ms=res.latency_ms,
                error_message=None,
            )
            query_traces.append(
                QueryTrace(
                    task_id=task.task_id,
                    engine=engine,
                    code=code,
                    row_count=res.row_count,
                    latency_ms=res.latency_ms,
                    attempt=attempt,
                    status="ok",
                )
            )
        except Exception as exc:
            err_msg = str(exc)
            exec_result = TaskExecutionResult(
                task_id=task.task_id,
                title=task.title,
                kind=task.kind,
                engine=engine,
                query_or_code=code,
                status="error",
                row_count=0,
                columns=[],
                records=[],
                unit=task.expected_unit,
                latency_ms=0.0,
                error_message=err_msg,
            )
            query_traces.append(
                QueryTrace(
                    task_id=task.task_id,
                    engine=engine,
                    code=code,
                    row_count=0,
                    latency_ms=0.0,
                    attempt=attempt,
                    status="error",
                    error_message=err_msg,
                )
            )
        existing_results[task.task_id] = exec_result

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="analytics",
            status="retried" if retry_count > 0 else "completed",
            latency_ms=latency_ms,
            detail=f"Executed {len(ordered_tasks)} tasks across DuckDB/Polars (attempt {retry_count + 1}).",
        )
    )
    return {
        "analytics_results": existing_results,
        "query_traces": query_traces,
        "node_traces": traces,
    }
