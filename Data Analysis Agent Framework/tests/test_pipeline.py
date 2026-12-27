"""Integration tests for the LangGraph pipeline, verifier retry loop, partial isolation, and FastAPI routes."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.agents.verifier import run_verifier
from backend.api.main import create_app
from backend.core.graph import run_analysis_pipeline
from backend.core.schemas import AnalysisPlan, DataProfile, ColumnProfile, PlannedTask, TaskExecutionResult


@pytest.fixture
def sample_csv_path(tmp_path: Path) -> Path:
    df = pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=60, freq="D").astype(str),
            "region": ["North", "South", "East"] * 20,
            "temperature_max (°C)": [20.0 + (i % 15) for i in range(60)],
            "precipitation (mm)": [0.0 if i % 4 else 14.5 for i in range(60)],
        }
    )
    path = tmp_path / "weather_sample.csv"
    df.to_csv(path, index=False)
    return path


@pytest.fixture
def sample_parquet_path(tmp_path: Path, sample_csv_path: Path) -> Path:
    df = pd.read_csv(sample_csv_path)
    pq_path = tmp_path / "weather_sample.parquet"
    df.to_parquet(pq_path, index=False)
    return pq_path


def test_end_to_end_pipeline_csv_and_parquet(sample_csv_path: Path, sample_parquet_path: Path):
    for p in (sample_csv_path, sample_parquet_path):
        payload = run_analysis_pipeline(
            dataset_path=str(p),
            dataset_name=p.name,
            use_llm=False,
        )
        assert payload.global_status == "ok"
        assert payload.profile.row_count == 60
        assert len(payload.kpis) >= 3
        assert len(payload.charts) >= 4
        assert all(k.status == "ok" for k in payload.kpis)
        assert all(c.status == "ok" and c.spec_json is not None for c in payload.charts)
        assert len(payload.insights.key_drivers) >= 2  # only what the cards and summary don't already say
        assert len(payload.insights.follow_up_queries) == 3
        assert len(payload.provenance.node_traces) >= 6
        assert "goal" not in payload.model_dump()


def test_large_dataset_uses_polars_profiler(tmp_path: Path):
    n = 2200
    df = pd.DataFrame(
        {
            "date": pd.date_range("2020-01-01", periods=n, freq="D").astype(str),
            "metric_a": [float(i % 40) for i in range(n)],
            "metric_b": [float((i % 40) * 1.5 + 2.0) for i in range(n)],
        }
    )
    large_csv = tmp_path / "large.csv"
    df.to_csv(large_csv, index=False)
    payload = run_analysis_pipeline(
        dataset_path=str(large_csv),
        dataset_name=large_csv.name,
        use_llm=False,
    )
    assert payload.profile.engine_used == "polars"
    assert payload.global_status == "ok"
    assert len(payload.profile.top_correlations) >= 1
    assert payload.profile.top_correlations[0].pearson_r > 0.95
    assert any(c.chart_type == "heatmap" for c in payload.charts)


def test_verifier_triggers_retry_and_respects_max_retries():
    profile = DataProfile(
        dataset_name="test.csv",
        file_format="csv",
        row_count=10,
        column_count=1,
        columns=[
            ColumnProfile(
                name="val",
                dtype="float64",
                semantic_type="numeric",
                null_count=0,
                null_pct=0.0,
                cardinality=10,
            )
        ],
    )
    plan = AnalysisPlan(
        goal="Check retry",
        tasks=[
            PlannedTask(task_id="t1", title="Empty KPI", kind="kpi", objective="Check empty"),
            PlannedTask(task_id="t2", title="Chart 1", kind="chart", chart_type="bar", objective="C1"),
            PlannedTask(task_id="t3", title="Chart 2", kind="chart", chart_type="line", objective="C2"),
        ],
    )
    results = {
        "t1": TaskExecutionResult(
            task_id="t1",
            title="Empty KPI",
            kind="kpi",
            engine="duckdb_sql",
            query_or_code="SELECT AVG(val) AS value FROM dataset WHERE val > 9999",
            status="ok",
            row_count=0,
            records=[],
        ),
        "t2": TaskExecutionResult(
            task_id="t2",
            title="Chart 1",
            kind="chart",
            engine="duckdb_sql",
            query_or_code="SELECT val, COUNT(*) AS c FROM dataset GROUP BY 1",
            status="ok",
            row_count=2,
            columns=["val", "c"],
            records=[{"val": 1, "c": 5}, {"val": 2, "c": 5}],
        ),
        "t3": TaskExecutionResult(
            task_id="t3",
            title="Chart 2",
            kind="chart",
            engine="duckdb_sql",
            query_or_code="SELECT val, COUNT(*) AS c FROM dataset GROUP BY 1",
            status="ok",
            row_count=2,
            columns=["val", "c"],
            records=[{"val": 1, "c": 5}, {"val": 2, "c": 5}],
        ),
    }

    report0, repairs0 = run_verifier(plan, results, profile, retry_count=0, max_retries=2)
    assert report0.passed is False
    assert report0.retry_needed is True
    assert "t1" in repairs0

    # At max retries (retry_count == 2), retry_needed must become False
    report2, _ = run_verifier(plan, results, profile, retry_count=2, max_retries=2)
    assert report2.passed is False
    assert report2.retry_needed is False


def test_partial_widget_failure_isolation_in_graph(sample_csv_path: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.agents import planner

    orig_build = planner.build_deterministic_plan

    def _plan_with_unrepairable_chart(profile: DataProfile, goal: str) -> AnalysisPlan:
        base = orig_build(profile, goal)
        # Replace the last chart with an unrepairable reference to a nonexistent column without target_columns
        base.tasks[-1] = PlannedTask(
            task_id="chart_broken",
            title="Broken Metric Chart",
            kind="chart",
            chart_type="bar",
            engine="duckdb_sql",
            target_columns=[],
            sql_hint='SELECT "nonexistent_col" AS x, COUNT(*) AS y FROM dataset GROUP BY 1',
            objective="Verify partial isolation",
        )
        return base

    monkeypatch.setattr(planner, "build_deterministic_plan", _plan_with_unrepairable_chart)
    payload = run_analysis_pipeline(
        dataset_path=str(sample_csv_path),
        dataset_name=sample_csv_path.name,
        goal="Test partial failure",
        use_llm=False,
    )
    assert payload.global_status == "partial"
    assert payload.provenance.retry_count == 2
    broken = [c for c in payload.charts if c.id == "chart_broken"][0]
    healthy = [c for c in payload.charts if c.id != "chart_broken"]
    assert broken.status == "error"
    assert broken.error_message is not None
    assert all(c.status == "ok" and c.spec_json is not None for c in healthy)


def test_fastapi_upload_and_sync_analyze(sample_csv_path: Path):
    app = create_app()
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    with sample_csv_path.open("rb") as f:
        up = client.post("/api/datasets/upload", files={"file": ("weather_sample.csv", f, "text/csv")})
    assert up.status_code == 200
    dataset_id = up.json()["dataset_id"]

    res = client.post(
        "/api/analyze?sync=true",
        json={"dataset_id": dataset_id, "use_llm": False},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["global_status"] == "ok"
    assert "goal" not in body
    assert len(body["kpis"]) >= 3
    assert len(body["charts"]) >= 4

    run_check = client.get(f"/api/runs/{body['run_id']}")
    assert run_check.status_code == 200
    assert run_check.json()["status"] == "completed"

    removed = client.get("/api/sample-datasets")
    assert removed.status_code == 404


def test_dirty_strings_slash_dates_and_sql_reserved_keywords(tmp_path: Path):
    df = pd.DataFrame(
        {
            "date": [f"2024/01/{(i % 28) + 1:02d}" for i in range(45)],
            "group": ["North", "South", "East"] * 15,
            "order": [f"${1000 + i * 25:,}.50" if i % 7 != 0 else "N/A" for i in range(45)],
            "value": [10.0 + (i % 9) * 2.5 for i in range(45)],
            "select": [100 + i for i in range(45)],
        }
    )
    p = tmp_path / "dirty_reserved.csv"
    df.to_csv(p, index=False)
    payload = run_analysis_pipeline(str(p), p.name, use_llm=False)
    assert payload.global_status == "ok"
    assert len(payload.kpis) >= 3
    assert len(payload.charts) >= 4
    assert all(k.status == "ok" for k in payload.kpis)
    assert all(c.status == "ok" for c in payload.charts)


def test_categorical_only_and_single_numeric_datasets(tmp_path: Path):
    cat_df = pd.DataFrame(
        {
            "department": ["Sales", "Engineering", "Support", "Sales"] * 10,
            "region": ["APAC", "EMEA", "NA", "LATAM"] * 10,
        }
    )
    cat_path = tmp_path / "categorical_only.csv"
    cat_df.to_csv(cat_path, index=False)
    cat_payload = run_analysis_pipeline(str(cat_path), cat_path.name, use_llm=False)
    assert cat_payload.global_status == "ok"
    assert len(cat_payload.kpis) >= 2
    assert len(cat_payload.charts) >= 2

    one_num_df = pd.DataFrame({"latency_ms": [12.4, 15.1, 19.8, 11.2, 42.0, 14.5] * 8})
    one_path = tmp_path / "single_num.csv"
    one_num_df.to_csv(one_path, index=False)
    one_payload = run_analysis_pipeline(str(one_path), one_path.name, use_llm=False)
    assert one_payload.global_status == "ok"
    assert len(one_payload.kpis) >= 2
    assert len(one_payload.charts) >= 2
