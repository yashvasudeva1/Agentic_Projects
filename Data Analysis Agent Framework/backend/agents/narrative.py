"""Narrative Node: generates deep grounded analytical synthesis strictly from verified numerical outputs."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

from backend.core.config import INTERNAL_ANALYSIS_GOAL, get_settings
from backend.core.schemas import (
    ChartWidget,
    DashboardPayload,
    DataProfile,
    GlobalStatus,
    InsightsPayload,
    KPICard,
    NodeTrace,
    ProvenancePayload,
    TaskExecutionResult,
    VerificationReport,
    is_restated,
    plain_name,
)
from backend.core.state import AnalysisGraphState


NARRATIVE_SYSTEM_PROMPT = """You are a senior statistician writing up verified results for a decision maker. \
Produce an InsightsPayload.

## Grounding (overrides everything below)
- Cite only numbers, labels and dates that appear in the input. Never estimate, extrapolate, forecast or invent. \
If a statistic was not computed, say it was not, rather than guessing it.
- Keep units exactly as given. Round consistently, to at most 2 decimals.
- A chart marked "partial_rows" shows only its first and last rows: do not claim a maximum, minimum or trend from it.

## Interpretation
- Say what a figure means, not only what it is. Lead with the finding, then the number that supports it.
- Spread and shape: compare mean with median to describe skew; use IQR, percentiles and outlier share to say how \
typical the "average" really is.
- Change: give both endpoints and the absolute difference. Distinguish seasonality from long-run change, and \
do not call a difference a trend when it rests on two points or on partly covered periods.
- Association: call |r| below 0.3 weak, 0.3 to 0.6 moderate, above 0.6 strong, and say the direction in words. \
Correlation is not causation; note likely confounders such as season or time, and pairs that are related by \
definition.
- Do not use "significant" in the statistical sense: no significance tests or confidence intervals are computed.
- Weigh data quality: missing values, small groups, duplicates, outliers and failed checks limit what can be concluded.

## Audience
Write for business stakeholders, not analysts: short everyday sentences, column names said in plain words \
("temperature max", not "temperature_2m_max (°C)"). Do not write "Pearson r", "IQR", "percentile", "skewed" or \
"standard deviation"; say what they mean instead.

## Fields
- executive_summary: 4 to 7 sentences: what the data covers, the most important findings, and the main limit on them.
- key_drivers: 6 to 8 items, each one distinct finding with its supporting numbers. "Driver" means a notable \
pattern, not a proven cause.
- caveats: 2 to 5 specific limitations that would change how a reader uses these results.
- synthesis_mode: 'llm'."""


def _summarize_verified_tables(
    kpis: list[KPICard],
    charts: list[ChartWidget],
    results: dict[str, TaskExecutionResult],
) -> dict[str, Any]:
    verified_kpis = [
        {"label": k.label, "value": k.formatted_value, "delta": k.delta}
        for k in kpis
        if k.status == "ok"
    ]
    verified_charts: list[dict[str, Any]] = []
    for c in charts:
        if c.status != "ok" or c.id.startswith("explore_"):  # browsing charts would swamp the prompt
            continue
        res = results.get(c.id)
        if not res or not res.records:
            continue
        table: dict[str, Any] = {"title": c.title, "row_count": res.row_count, "columns": res.columns}
        if len(res.records) <= 60:
            table["rows"] = res.records
        else:
            table["partial_rows"] = {"head": res.records[:3], "tail": res.records[-3:]}
        verified_charts.append(table)
    return {"kpis": verified_kpis, "charts": verified_charts}


def _comparable(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop partly covered periods (n_obs) and groups too small to compare (record_count < 5)."""
    most = max((r.get("n_obs") or 0 for r in records), default=0)
    return [
        r for r in records
        if ("n_obs" not in r or r["n_obs"] >= 0.9 * most) and ("record_count" not in r or r["record_count"] >= 5)
    ]


def _number(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _period(label: Any) -> str:
    """'2024-05' -> 'May 2024', '05' -> 'May'; anything else is already readable."""
    text = str(label)
    for fmt, out in (("%Y-%m-%d", "%d %B %Y"), ("%Y-%m", "%B %Y"), ("%m", "%B")):
        try:
            return datetime.strptime(text, fmt).strftime(out)
        except ValueError:
            continue
    return text


def _shape_findings(profile: DataProfile, primary: str | None) -> list[str]:
    """Zeros and lopsided values: both change what an average of the headline measure is worth."""
    col = next((c for c in profile.columns if c.name == primary), None)
    if col is None or col.mean_val is None or col.median_val is None:
        return []
    name = plain_name(col.name)
    found = []
    if (col.zero_pct or 0) >= 30:
        found.append(f"{_number(col.zero_pct)}% of records have no {name} at all, so the average is not a typical record.")
    # measured against the middle half: extreme values inflate the std dev and would hide their own skew
    iqr = (col.q75_val or 0) - (col.q25_val or 0)
    if iqr > 0 and abs(col.mean_val - col.median_val) / iqr >= 0.15:
        large = col.mean_val > col.median_val
        found.append(
            f"A few very {'large' if large else 'small'} values pull the average {name} to {_number(col.mean_val)}, "
            f"while a typical record is nearer {_number(col.median_val)}."
        )
    return found


def _chart_finding(chart_id: str, res: TaskExecutionResult, subject: str) -> str | None:
    """The highest and lowest point of a chart, as a sentence."""
    if len(res.columns) < 2:
        return None
    x_col, y_col = res.columns[0], res.columns[1]
    rows = [r for r in _comparable(res.records) if isinstance(r.get(y_col), (int, float))]
    if len(rows) < 2 or chart_id == "chart_regime":
        return None
    top, low = max(rows, key=lambda r: r[y_col]), min(rows, key=lambda r: r[y_col])
    if x_col == "month_num":
        return (
            f"Across the calendar year, average {subject} is highest in {_period(top[x_col])} "
            f"({_number(top[y_col])}) and lowest in {_period(low[x_col])} ({_number(low[y_col])})."
        )
    if chart_id == "chart_slice":
        def _group(row: dict[str, Any]) -> str:
            count = f", {row['record_count']:,} records" if "record_count" in row else ""
            return f"{row[x_col]} ({_number(row[y_col])}{count})"
        return f"The average {subject} is highest for {_group(top)} and lowest for {_group(low)}."
    when = {"chart_annual_shift": "By year", "chart_trend": "Over time"}[chart_id]
    return (
        f"{when}, average {subject} was highest in {_period(top[x_col])} ({_number(top[y_col])}) "
        f"and lowest in {_period(low[x_col])} ({_number(low[y_col])})."
    )


def build_deterministic_insights(
    profile: DataProfile,
    goal: str,
    kpis: list[KPICard],
    charts: list[ChartWidget],
    results: dict[str, TaskExecutionResult],
    verification: VerificationReport,
    primary: str | None = None,
) -> InsightsPayload:
    """Plain-language findings for people who are not analysts, built only from checked results."""
    ok_kpis = [k for k in kpis if k.status == "ok" and k.delta]
    failed_widgets = [k.label for k in kpis if k.status != "ok"] + [c.title for c in charts if c.status != "ok"]
    subject = plain_name(primary) if primary else "value"

    span = ""
    if profile.date_range:
        start, end = (datetime.fromisoformat(profile.date_range[k][:10]).strftime("%d %B %Y") for k in ("min", "max"))
        span = f", dated {start} to {end}"
    sentences = [f"This report covers {profile.row_count:,} records from {profile.dataset_name}{span}."]
    sentences += [k.delta for k in ok_kpis[:3]]

    annual = results.get("chart_annual_shift")
    if annual and annual.status == "ok":
        years = [r for r in annual.records if isinstance(r.get("annual_mean"), (int, float))]
        full = _comparable(years)
        if len(full) >= 2:
            first, last = full[0], full[-1]
            sentences.append(
                f"Average {subject} was {_number(first['annual_mean'])} in {first['year']} "
                f"and {_number(last['annual_mean'])} in {last['year']}."
            )
            left_out = [str(r["year"]) for r in years if r not in full]
            if left_out:
                sentences.append(f"{', '.join(left_out)} is not compared because only part of it is in the data.")

    drivers = _shape_findings(profile, primary)
    grouped = any(k.id == "kpi_driver" for k in ok_kpis)
    for chart_id in ("chart_slice", "chart_trend"):
        res = results.get(chart_id)
        if chart_id == "chart_slice" and grouped and res and "month_num" not in res.columns:
            continue
        finding = _chart_finding(chart_id, res, subject) if res and res.status == "ok" else None
        if finding:
            drivers.append(finding)
    drivers += [k.delta for k in ok_kpis[3:]]
    if not drivers:
        drivers = [k.delta for k in ok_kpis] or ["The data does not show a pattern strong enough to report."]

    pairs = [p for p in profile.top_correlations if not is_restated(p)]
    caveats = []
    if pairs:
        caveats.append(
            "These results describe what is in the data. A difference or a link does not prove that one thing "
            "causes another, and no statistical tests were run to rule out chance."
        )
    caveats += profile.quality_warnings[:5]
    if failed_widgets:
        caveats.append(f"Left out because they could not be checked: {', '.join(failed_widgets)}.")
    caveats += [issue.message for issue in verification.issues[:3] if issue.severity == "warning"]
    if not caveats:
        caveats.append("No data quality problems were found by the automatic checks.")

    return InsightsPayload(
        executive_summary=" ".join(sentences),
        key_drivers=drivers[:8],
        caveats=caveats[:6],
        follow_up_queries=[
            "Focus: Extreme Outliers & Tail Risk",
            "Focus: Seasonal & Period-over-Period Cycles",
            "Focus: Multivariate Feature Correlations",
        ],
        synthesis_mode="deterministic",
    )


def _try_llm_narrative(
    profile: DataProfile,
    goal: str,
    verified_context: dict[str, Any],
    model_name: str,
) -> InsightsPayload | None:
    try:
        from langchain_openai import ChatOpenAI
    except Exception:
        return None

    column_stats = [
        c.model_dump(
            include={"name", "unit", "null_pct", "mean_val", "median_val", "std_val", "q25_val", "q75_val",
                     "min_val", "max_val", "zero_pct", "outlier_pct"},
            exclude_none=True,
        )
        for c in profile.columns[:30]
        if c.semantic_type == "numeric"
    ]
    user_prompt = (
        f"Directive: {goal}\n"
        f"Dataset: {profile.dataset_name} ({profile.row_count} rows, date range={profile.date_range}, "
        f"correlations={profile.top_correlations[:5]}, warnings={profile.quality_warnings})\n"
        f"Column statistics: {column_stats}\n"
        f"Verified Outputs: {verified_context}"
    )
    try:
        llm = ChatOpenAI(model=model_name, temperature=0.0, timeout=15)
        structured = llm.with_structured_output(InsightsPayload)
        out = structured.invoke(
            [
                {"role": "system", "content": NARRATIVE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ]
        )
        if isinstance(out, InsightsPayload) and out.executive_summary:
            out.follow_up_queries = [
                "Focus: Extreme Outliers & Tail Risk",
                "Focus: Seasonal & Period-over-Period Cycles",
                "Focus: Multivariate Feature Correlations",
            ]
            out.synthesis_mode = "llm"
            return out
    except Exception:
        return None
    return None


def _compute_global_status(kpis: list[KPICard], charts: list[ChartWidget]) -> GlobalStatus:
    widgets = list(kpis) + list(charts)
    if not widgets:
        return "error"
    ok_count = sum(1 for w in widgets if w.status == "ok")
    if ok_count == len(widgets):
        return "ok"
    if ok_count > 0:
        return "partial"
    return "error"


def narrative_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Narrative Node + final DashboardPayload assembly."""
    t0 = time.perf_counter()
    settings = get_settings()
    profile = state["profile"]
    goal = state.get("goal") or INTERNAL_ANALYSIS_GOAL
    kpis = state["kpis"]
    charts = state["charts"]
    results = state["analytics_results"]
    verification = state["verification"]
    use_llm = state.get("use_llm", settings.use_llm) and bool(os.getenv("OPENAI_API_KEY"))

    verified_context = _summarize_verified_tables(kpis, charts, results)
    insights = (
        _try_llm_narrative(profile, goal, verified_context, settings.llm_model)
        if use_llm
        else None
    )
    if insights is None:
        primary = next((t.target_columns[-1] for t in state["plan"].tasks if t.task_id == "chart_box_spread"), None)
        insights = build_deterministic_insights(profile, goal, kpis, charts, results, verification, primary)

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="narrative",
            status="completed",
            latency_ms=latency_ms,
            detail=f"Synthesized deep grounded report ({len(insights.key_drivers)} drivers).",
        )
    )

    total_latency_ms = round(
        (time.perf_counter() - state.get("started_at_perf", t0)) * 1000.0, 2
    )
    provenance = ProvenancePayload(
        retry_count=state.get("retry_count", 0),
        max_retries=settings.max_verifier_retries,
        total_latency_ms=total_latency_ms,
        node_traces=traces,
        queries=state.get("query_traces", []),
        verification_issues=verification.issues,
    )

    dashboard = DashboardPayload(
        schema_version=settings.schema_version,
        run_id=state["run_id"],
        dataset_name=profile.dataset_name,
        generated_at=datetime.now(timezone.utc),
        global_status=_compute_global_status(kpis, charts),
        profile=profile,
        kpis=kpis,
        charts=charts,
        insights=insights,
        provenance=provenance,
    )
    return {
        "insights": insights,
        "node_traces": traces,
        "dashboard": dashboard,
    }
