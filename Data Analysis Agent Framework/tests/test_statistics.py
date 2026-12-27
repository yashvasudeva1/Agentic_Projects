"""The report built without an AI model must not overstate what the numbers show."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from backend.core.graph import run_analysis_pipeline


def _run(frame: pd.DataFrame, tmp_path: Path):
    path = tmp_path / "s.csv"
    frame.to_csv(path, index=False)
    return run_analysis_pipeline(str(path), path.name, use_llm=False)


def test_weak_correlation_partial_year_skew_and_counts(tmp_path: Path):
    rng = np.random.default_rng(3)
    days = pd.date_range("2022-01-01", "2024-02-15")  # 2024 is only partly covered
    n = len(days)
    region = rng.choice(["North", "South"], n)
    region[:2] = "Tiny"
    revenue = rng.lognormal(6, 0.8, n)
    revenue[:2] = 1e5  # a two-row group with huge values must not be reported as the top group
    payload = _run(
        pd.DataFrame({"date": days, "region": region, "revenue": revenue, "noise": rng.random(n)}), tmp_path
    )
    text = " ".join([payload.insights.executive_summary, *payload.insights.key_drivers])
    assert "No two measures move together in a meaningful way" in text
    assert "2024 is not compared because only part of it is in the data" in text
    assert "A few very large values" in text
    assert "Tiny (" not in text
    assert any("does not prove" in c for c in payload.insights.caveats)
    for chart in payload.charts:
        if chart.chart_type in {"bar", "line"}:
            assert not {"Record Count", "N Obs"} & {t.get("name") for t in chart.spec_json["data"]}


def test_restated_columns_are_not_reported_as_a_relationship(tmp_path: Path):
    a = np.arange(200.0)
    payload = _run(pd.DataFrame({"length_cm": a, "length_mm": a * 10, "score": (a * a) % 37}), tmp_path)
    scatter = next(c for c in payload.charts if c.id == "chart_relationship")
    assert not {"length_cm", "length_mm"} <= set(scatter.title.replace(":", " ").split())
    text = " ".join([payload.insights.executive_summary, *payload.insights.key_drivers])
    assert "r = +1.000" not in text


def test_headline_kpis_are_findings_with_correct_numbers(tmp_path: Path):
    rng = np.random.default_rng(5)
    days = pd.date_range("2022-01-01", periods=800)
    frame = pd.DataFrame({
        "date": days,
        "region": rng.choice(["North", "South", "East"], 800),
        "revenue": np.round(rng.lognormal(5, 0.5, 800), 2),
        "units": rng.integers(1, 9, 800),
    })
    frame.loc[frame.region == "North", "revenue"] *= 3  # the grouping that matters
    frame.loc[frame.date.dt.strftime("%Y-%m") == "2023-05", "revenue"] += 5000  # the odd month
    kpis = {k.id: k for k in _run(frame, tmp_path).kpis}

    assert not any(k.label.startswith(("Mean", "Median", "Total", "Std")) for k in kpis.values())
    last = days[-1]
    now = frame[frame.date > last - pd.Timedelta(days=365)].revenue.sum()
    before = frame[(frame.date <= last - pd.Timedelta(days=365)) & (frame.date > last - pd.Timedelta(days=730))]
    assert kpis["kpi_change"].value == f"{(now - before.revenue.sum()) * 100 / before.revenue.sum():+.1f}%"
    assert kpis["kpi_unusual"].value == "May 2023"
    assert kpis["kpi_driver"].value == "region" and '"North" has the highest average revenue' in kpis["kpi_driver"].delta
    top = frame.revenue.nlargest(80).sum() / frame.revenue.sum()
    assert kpis["kpi_concentration"].value == f"{top * 100:.0f}%"
    q1, q3 = frame.revenue.quantile([0.25, 0.75])
    u1, u3 = frame.units.quantile([0.25, 0.75])
    extreme = (frame.revenue > q3 + 3 * (q3 - q1)) | (frame.revenue < q1 - 3 * (q3 - q1)) | (
        (frame.units > u3 + 3 * (u3 - u1)) | (frame.units < u1 - 3 * (u3 - u1)))
    assert kpis["kpi_anomalies"].value == f"{extreme.sum():,}"
    # stakeholders read these: no analyst shorthand, no raw column syntax
    payload = _run(frame, tmp_path)
    prose = " ".join(
        [payload.insights.executive_summary, *payload.insights.key_drivers, *payload.insights.caveats]
        + [f"{k.label} {k.delta}" for k in payload.kpis]
    )
    for jargon in ("Pearson", "IQR", "eta", "std dev", "skew", "duckdb", "polars", "r = "):
        assert not re.search(rf"\b{re.escape(jargon)}", prose, re.IGNORECASE), jargon
