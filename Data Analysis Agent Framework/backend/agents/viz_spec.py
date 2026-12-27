"""Viz Spec Node: converts verified result tables into declarative Plotly JSON specifications."""

from __future__ import annotations

import time
from typing import Any

from backend.core.schemas import (
    ChartWidget,
    KPICard,
    NodeTrace,
    PlannedTask,
    TaskExecutionResult,
    VerificationReport,
)
from backend.core.state import AnalysisGraphState

# Colour-blind-validated categorical order (dataviz reference palette); at most 3 series are plotted.
_PALETTE = ["#257de0", "#f47230", "#00b894"]
_SEQUENTIAL = [[0, "#cce3fd"], [0.5, "#519ced"], [1, "#0e3d7e"]]
_DIVERGING = [[0, "#dc3c3d"], [0.5, "#efefef"], [1, "#257de0"]]
_CONFIG = {"responsive": True, "displaylogo": False}

_GROUPS = {
    "explore_dist": "Distributions", "chart_box": "Distributions", "chart_distribution": "Distributions",
    "explore_trend": "Over time", "explore_season": "Over time", "chart_trend": "Over time",
    "chart_annual": "Over time", "explore_count": "Categories", "chart_slice": "Categories",
    "chart_share": "Categories", "chart_secondary": "Categories", "chart_regime": "Relationships",
    "chart_corr": "Relationships", "chart_relationship": "Relationships", "explore_missing": "Data quality",
    "chart_schema": "Data quality",
}
_GROUP_BY_TYPE = {"histogram": "Distributions", "box": "Distributions", "line": "Over time",
                  "scatter": "Relationships", "heatmap": "Relationships"}


def chart_group(task: PlannedTask) -> str:
    for prefix, group in _GROUPS.items():
        if task.task_id.startswith(prefix):
            return group
    return _GROUP_BY_TYPE.get(task.chart_type or "bar", "Categories")


def _base_layout(x_title: str, y_title: str) -> dict[str, Any]:
    # no title: the card and the PDF heading already carry it
    axis = {"gridcolor": "#e7e7e7", "zerolinecolor": "#c2c2c2", "linecolor": "#c2c2c2", "automargin": True}
    return {
        "paper_bgcolor": "#ffffff",
        "plot_bgcolor": "#ffffff",
        "font": {"family": "IBM Plex Sans, system-ui, sans-serif", "size": 12, "color": "#666666"},
        "margin": {"l": 56, "r": 16, "t": 16, "b": 48},
        "xaxis": {**axis, "title": {"text": x_title, "standoff": 10}},
        "yaxis": {**axis, "title": {"text": y_title, "standoff": 10}},
        "legend": {"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
        "hoverlabel": {"bgcolor": "#ffffff", "bordercolor": "#c2c2c2", "font": {"color": "#191919"}},
        "hovermode": "closest",
        "barcornerradius": 4,
    }


def _horizontal_bars(labels: list[str], values: list[Any], value_title: str) -> dict[str, Any]:
    layout = _base_layout(value_title, "")
    layout["yaxis"].update({"autorange": "reversed", "type": "category"})
    data = [{"type": "bar", "orientation": "h", "x": values, "y": labels, "marker": {"color": _PALETTE[0]},
             "hovertemplate": "%{y}: %{x:,}<extra></extra>"}]
    return {"data": data, "layout": layout, "config": _CONFIG}


_SERIES_NAMES = {
    "avg_value": "Average", "mean_value": "Average", "annual_mean": "Average",
    "median_value": "Typical (middle) value", "rolling_3p_avg": "3-period average", "peak_value": "Highest",
    "max_value": "Highest", "min_value": "Lowest", "p90_value": "High end (90% are below)",
    "annual_p90": "High end (90% are below)",
}


def _short_label(name: str) -> str:
    return name.split(" (")[0].replace("_", " ")


def build_plotly_spec(task: PlannedTask, result: TaskExecutionResult) -> dict[str, Any]:
    """Generate a declarative Plotly JSON spec (`data`, `layout`, `config`) from verified records."""
    cols = result.columns
    records = result.records
    chart_type = task.chart_type or "bar"
    if not cols or not records:
        raise ValueError("Cannot build chart specification from empty columns or records.")

    named = task.target_columns and result.unit and f"({result.unit})" in task.target_columns[-1]
    unit_suffix = f" ({result.unit})" if result.unit and not named else ""

    if chart_type == "heatmap" and len(cols) >= 3:
        x_col, y_col, z_col = cols[0], cols[1], cols[2]
        x_labels = list(dict.fromkeys(str(r.get(x_col, "")) for r in records))
        y_labels = list(dict.fromkeys(str(r.get(y_col, "")) for r in records))
        lookup = {(str(r.get(x_col, "")), str(r.get(y_col, ""))): r.get(z_col) for r in records}
        z_matrix = [[lookup.get((xv, yv)) for xv in x_labels] for yv in y_labels]  # no data stays blank, not 0
        is_correlation = z_col == "r"
        trace = {
            "type": "heatmap",
            "x": [_short_label(x) for x in x_labels] if is_correlation else x_labels,
            "y": [_short_label(y) for y in y_labels] if is_correlation else y_labels,
            "z": z_matrix,
            "xgap": 2,
            "ygap": 2,
            "colorscale": _DIVERGING if is_correlation else _SEQUENTIAL,
            "hovertemplate": "%{x} / %{y}: %{z:.2f}<extra></extra>",
        }
        if is_correlation:
            trace.update({"zmin": -1, "zmax": 1, "texttemplate": "%{z:.2f}"})
        layout = _base_layout("", "") if is_correlation else _base_layout("Month", "")
        layout["xaxis"].update({"type": "category", "tickangle": -30 if is_correlation else 0})
        layout["yaxis"]["type"] = "category"
        return {"data": [trace], "layout": layout, "config": _CONFIG}

    if chart_type == "histogram":
        binned = len(cols) >= 2
        points = [r for r in records if r.get(cols[0]) is not None]
        if not points:
            raise ValueError("No non-null values available for histogram.")
        name = task.target_columns[0] if task.target_columns else cols[0]
        trace = {"x": [r[cols[0]] for r in points], "name": name, "marker": {"color": _PALETTE[0]}}
        if binned:
            trace.update({"type": "bar", "y": [r[cols[1]] for r in points],
                          "hovertemplate": "around %{x:,.4~g}: %{y:,} rows<extra></extra>"})
            if "bin_width" in cols and points[0].get("bin_width"):
                trace["width"] = [r["bin_width"] * 0.92 for r in points]
        else:
            trace["type"] = "histogram"
        return {"data": [trace], "layout": _base_layout(f"{name}{unit_suffix}", "Rows"), "config": _CONFIG}

    if chart_type == "pie" and len(cols) >= 2:  # bars compare shares more accurately than slices
        return _horizontal_bars([str(r.get(cols[0], "")) for r in records], [r.get(cols[1]) for r in records], "Rows")

    if chart_type == "bar" and len(cols) == 2 and records and isinstance(records[0].get(cols[0]), str) \
            and isinstance(records[0].get(cols[1]), (int, float)) and cols[0] in ("category", "column"):
        label = {"frequency": "Rows", "record_count": "Rows", "count": "Rows", "missing_pct": "Missing (%)"}.get(
            cols[1], cols[1].replace("_", " ").title())
        return _horizontal_bars([str(r.get(cols[0], "")) for r in records], [r.get(cols[1]) for r in records], label)

    if chart_type == "scatter" and len(cols) >= 2:
        x_col, y_col = cols[0], cols[1]
        xs = [r[x_col] for r in records if r.get(x_col) is not None and r.get(y_col) is not None]
        ys = [r[y_col] for r in records if r.get(x_col) is not None and r.get(y_col) is not None]
        data = [
            {
                "type": "scatter",
                "mode": "markers",
                "x": xs,
                "y": ys,
                "marker": {"color": _PALETTE[0], "size": 8, "opacity": 0.55},
                "name": f"{_short_label(y_col)} vs {_short_label(x_col)}",
            }
        ]
        layout = _base_layout(x_col, y_col)
        return {"data": data, "layout": layout, "config": _CONFIG}

    if chart_type == "box":
        if len(cols) >= 2:
            g_col, v_col = cols[0], cols[1]
            data = [
                {
                    "type": "box",
                    "x": [str(r.get(g_col, "")) for r in records if r.get(v_col) is not None],
                    "y": [r[v_col] for r in records if r.get(v_col) is not None],
                    "marker": {"color": _PALETTE[0]},
                    "boxmean": "sd",
                    "name": _short_label(task.target_columns[-1] if task.target_columns else v_col),
                }
            ]
            layout = _base_layout(
                g_col.replace("_", " ").title(),
                f"{task.target_columns[-1] if task.target_columns else v_col}{unit_suffix}",
            )
            return {"data": data, "layout": layout, "config": _CONFIG}

        val_col = cols[0]
        data = [
            {
                "type": "box",
                "y": [r[val_col] for r in records if r.get(val_col) is not None],
                "name": val_col,
                "marker": {"color": _PALETTE[0]},
            }
        ]
        layout = _base_layout("", f"{val_col}{unit_suffix}")
        return {"data": data, "layout": layout, "config": _CONFIG}

    x_col = cols[0]
    numeric_y_cols = [c for c in cols[1:] if any(isinstance(r.get(c), (int, float)) for r in records)]
    if not numeric_y_cols and len(cols) >= 2:
        numeric_y_cols = [cols[1]]
    # sample sizes don't share an axis with averages; show them on hover instead
    count_col = next((c for c in numeric_y_cols if c in ("record_count", "n_obs")), None)
    if count_col and len(numeric_y_cols) > 1:
        numeric_y_cols.remove(count_col)
    else:
        count_col = None
    if not numeric_y_cols:
        xs = [str(r.get(x_col, "")) for r in records]
        ys = list(range(1, len(xs) + 1))
        data = [{"type": "bar", "x": xs, "y": ys, "marker": {"color": _PALETTE[0]}}]
        layout = _base_layout(x_col, "Index")
        return {"data": data, "layout": layout, "config": _CONFIG}

    x_vals = [r.get(x_col) for r in records]
    data = []
    for idx, y_col in enumerate(numeric_y_cols[:3]):
        trace: dict[str, Any] = {
            "x": x_vals,
            "y": [r.get(y_col) for r in records],
            "name": _SERIES_NAMES.get(y_col, y_col.replace("_", " ").title()),
        }
        if count_col:
            trace["hovertext"] = [f"n={r.get(count_col):,}" for r in records]
        if chart_type == "line":
            trace["type"] = "scatter"
            trace["mode"] = "lines"
            if y_col == "peak_value":  # dwarfs the averages; one click in the legend shows it
                trace["visible"] = "legendonly"
            trace["line"] = {
                "color": _PALETTE[idx % len(_PALETTE)],
                "width": 2,
                "dash": "solid" if idx == 0 else ("dash" if idx == 1 else "dot"),
            }
        else:
            trace["type"] = "bar"
            trace["marker"] = {"color": _PALETTE[idx % len(_PALETTE)]}
        data.append(trace)

    y_title = f"{task.target_columns[-1] if task.target_columns else numeric_y_cols[0]}{unit_suffix}"
    layout = _base_layout(x_col.replace("_", " ").title(), y_title)
    if chart_type == "bar" and len(data) > 1:
        layout["barmode"] = "group"
    if chart_type == "line":
        layout["hovermode"] = "x unified"
    return {"data": data, "layout": layout, "config": _CONFIG}


def viz_spec_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Viz Spec Node."""
    t0 = time.perf_counter()
    plan = state["plan"]
    results = state["analytics_results"]
    verification: VerificationReport = state["verification"]

    issues_by_task: dict[str, list[str]] = {}
    has_error_by_task: set[str] = set(verification.failed_task_ids)
    has_warn_by_task: set[str] = set()
    for issue in verification.issues:
        issues_by_task.setdefault(issue.task_id, []).append(issue.message)
        if issue.severity == "warning":
            has_warn_by_task.add(issue.task_id)

    kpis: list[KPICard] = []
    charts: list[ChartWidget] = []

    for task in plan.tasks:
        res = results.get(task.task_id)
        if res is None:
            if task.kind == "kpi":
                kpis.append(
                    KPICard(
                        id=task.task_id,
                        label=task.title,
                        status="error",
                        source_query="",
                        engine=task.engine,
                        verification_status="failed",
                        error_message="Missing task execution result.",
                    )
                )
            else:
                charts.append(
                    ChartWidget(
                        id=task.task_id,
                        title=task.title,
                        chart_type=task.chart_type or "bar",
                        group=chart_group(task),
                        description=task.objective,
                        status="error",
                        source_query="",
                        engine=task.engine,
                        verification_status="failed",
                        error_message="Missing task execution result.",
                    )
                )
            continue

        ver_status = (
            "failed"
            if task.task_id in has_error_by_task or res.status == "error"
            else ("warning" if task.task_id in has_warn_by_task else "verified")
        )
        err_msg = res.error_message or (
            "; ".join(issues_by_task.get(task.task_id, [])) if ver_status == "failed" else None
        )

        if task.kind == "kpi":
            kpis.append(
                KPICard(
                    id=task.task_id,
                    label=task.title,
                    value=res.kpi_value,
                    formatted_value=res.kpi_formatted or "N/A",
                    delta=res.kpi_delta,
                    unit=res.unit,
                    status="ok" if ver_status != "failed" else "error",
                    source_query=res.query_or_code,
                    engine=res.engine,
                    row_count=res.row_count,
                    verification_status=ver_status,  # type: ignore[arg-type]
                    error_message=err_msg,
                )
            )
        else:
            if ver_status == "failed":
                charts.append(
                    ChartWidget(
                        id=task.task_id,
                        title=task.title,
                        chart_type=task.chart_type or "bar",
                        group=chart_group(task),
                        description=task.objective,
                        spec_json=None,
                        status="error",
                        source_query=res.query_or_code,
                        engine=res.engine,
                        row_count=res.row_count,
                        verification_status="failed",
                        error_message=err_msg,
                    )
                )
            else:
                try:
                    spec = build_plotly_spec(task, res)
                    charts.append(
                        ChartWidget(
                            id=task.task_id,
                            title=task.title,
                            chart_type=task.chart_type or "bar",
                            group=chart_group(task),
                            description=task.objective,
                            spec_json=spec,
                            status="ok",
                            source_query=res.query_or_code,
                            engine=res.engine,
                            row_count=res.row_count,
                            verification_status=ver_status,  # type: ignore[arg-type]
                            error_message=None,
                        )
                    )
                except Exception as exc:
                    charts.append(
                        ChartWidget(
                            id=task.task_id,
                            title=task.title,
                            chart_type=task.chart_type or "bar",
                            group=chart_group(task),
                            description=task.objective,
                            spec_json=None,
                            status="error",
                            source_query=res.query_or_code,
                            engine=res.engine,
                            row_count=res.row_count,
                            verification_status="failed",
                            error_message=f"Chart spec error: {exc}",
                        )
                    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="viz_spec",
            status="completed",
            latency_ms=latency_ms,
            detail=f"Built {len(kpis)} KPI cards and {len(charts)} Plotly chart specs.",
        )
    )
    return {
        "kpis": kpis,
        "charts": charts,
        "node_traces": traces,
    }
