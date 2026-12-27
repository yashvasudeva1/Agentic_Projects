"""Unit tests for Pydantic schemas, DAG validation, and DashboardPayload contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.core.schemas import (
    AnalysisPlan,
    ChartWidget,
    ColumnProfile,
    DashboardPayload,
    DataProfile,
    InsightsPayload,
    KPICard,
    PlannedTask,
    ProvenancePayload,
)


def test_analysis_plan_accepts_valid_dag():
    plan = AnalysisPlan(
        goal="Analyze temperature trends",
        tasks=[
            PlannedTask(task_id="t1", title="Mean temp", kind="kpi", objective="Compute mean"),
            PlannedTask(
                task_id="t2",
                title="Monthly trend",
                kind="chart",
                chart_type="line",
                objective="Monthly mean",
                depends_on=["t1"],
            ),
            PlannedTask(
                task_id="t3",
                title="Distribution",
                kind="chart",
                chart_type="histogram",
                objective="Dist",
                depends_on=["t1"],
            ),
        ],
    )
    assert len(plan.tasks) == 3


def test_analysis_plan_rejects_cycle_and_unknown_deps():
    with pytest.raises(ValidationError, match="Cycle detected"):
        AnalysisPlan(
            goal="Cyclic plan",
            tasks=[
                PlannedTask(task_id="a", title="A", kind="kpi", objective="A", depends_on=["b"]),
                PlannedTask(task_id="b", title="B", kind="kpi", objective="B", depends_on=["a"]),
                PlannedTask(task_id="c", title="C", kind="kpi", objective="C"),
            ],
        )

    with pytest.raises(ValidationError, match="unknown task"):
        AnalysisPlan(
            goal="Unknown dep",
            tasks=[
                PlannedTask(
                    task_id="a", title="A", kind="kpi", objective="A", depends_on=["missing"]
                ),
                PlannedTask(task_id="b", title="B", kind="kpi", objective="B"),
                PlannedTask(task_id="c", title="C", kind="kpi", objective="C"),
            ],
        )


def test_dashboard_payload_partial_status_contract():
    profile = DataProfile(
        dataset_name="sample.csv",
        file_format="csv",
        row_count=10,
        column_count=1,
        columns=[
            ColumnProfile(
                name="temp (°C)",
                dtype="float64",
                semantic_type="numeric",
                unit="°C",
                null_count=0,
                null_pct=0.0,
                cardinality=10,
            )
        ],
    )
    payload = DashboardPayload(
        run_id="run123",
        dataset_name="sample.csv",
        global_status="partial",
        profile=profile,
        kpis=[
            KPICard(
                id="kpi_1",
                label="Mean Temp",
                value=25.4,
                formatted_value="25.40 °C",
                status="ok",
                source_query="SELECT AVG(\"temp (°C)\") FROM dataset",
                row_count=1,
            )
        ],
        charts=[
            ChartWidget(
                id="chart_1",
                title="Broken Chart",
                chart_type="bar",
                spec_json=None,
                status="error",
                source_query="SELECT bad FROM dataset",
                verification_status="failed",
                error_message="Column 'bad' not found",
            )
        ],
        insights=InsightsPayload(
            executive_summary="Mean temp is 25.40 °C.",
            key_drivers=["Mean temp: 25.40 °C"],
            caveats=["1 chart failed verification."],
            follow_up_queries=["Q1", "Q2", "Q3"],
        ),
        provenance=ProvenancePayload(),
    )
    serialized = payload.model_dump(mode="json")
    assert serialized["schema_version"] == "1.1.0"
    assert serialized["global_status"] == "partial"
    assert serialized["charts"][0]["status"] == "error"
    assert serialized["charts"][0]["error_message"] == "Column 'bad' not found"
