"""End-to-end check over awkward dataset shapes: every widget must succeed and the numbers must be right."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.agents.profiler import load_dataset, profile_dataframe
from backend.api.main import create_app
from backend.core.config import PROJECT_ROOT
from backend.core.graph import run_analysis_pipeline
from backend.core.pdf_export import generate_dashboard_pdf

_RNG = np.random.default_rng(0)
_DAYS = pd.date_range("2024-01-01", periods=300)


def _csv(frame: dict, **kwargs) -> bytes:
    return pd.DataFrame(frame).to_csv(index=False, **kwargs).encode("utf-8")


# name -> (file bytes, expected row count, expected semantic type per column)
CASES: dict[str, tuple[bytes, int, dict[str, str]]] = {
    "header_only": (b"a,b,c\n", 0, {"a": "text"}),
    "one_row": (b"a,b,city\n1,2,x\n", 1, {"a": "numeric"}),
    "all_null": (b"a,b\n,\n,\n,\n", 3, {"a": "text"}),
    "text_only": (_csv({"note": [f"free text {i} here" for i in range(300)]}), 300, {"note": "text"}),
    "dates_only": (_csv({"date": _DAYS}), 300, {"date": "datetime"}),
    "constant": (_csv({"a": [5] * 50, "b": ["x"] * 50}), 50, {"a": "numeric"}),
    "dmy_dates": (_csv({"date": _DAYS.strftime("%d/%m/%Y"), "v": _RNG.random(300)}), 300, {"date": "datetime"}),
    "month_names": (_csv({"date": _DAYS.strftime("%d %b %Y"), "v": _RNG.random(300)}), 300, {"date": "datetime"}),
    "year_month": (_csv({"month": _DAYS.strftime("%Y-%m"), "v": _RNG.random(300)}), 300, {"month": "datetime"}),
    "tz_dates": (_csv({"ts": _DAYS.tz_localize("Asia/Kolkata").astype(str), "v": _RNG.random(300)}), 300, {"ts": "datetime"}),
    "semicolon_decimal_comma": (
        b"city;temp\n" + b"".join(b"c%d;%d,5\n" % (i % 3, i) for i in range(50)), 50,
        {"city": "categorical", "temp": "numeric"},
    ),
    "tab": (b"a\tb\n" + b"".join(b"%d\t%d\n" % (i, i * 2) for i in range(50)), 50, {"a": "numeric", "b": "numeric"}),
    "cp1252": ("city,temp\n" + "München,1\n" * 20).encode("cp1252"),
    "utf16": ("city,temp\n" + "Delhi,1\nAgra,2\n" * 20).encode("utf-16"),
    "ragged": (b"a,b\n1,2\n3,4,5\n6\n7,8\n", 4, {"a": "numeric"}),
    "late_type_change": (
        b"n,v\n" + b"".join(b"%d,%d\n" % (i, i) for i in range(500)) + b"".join(b"%d,%d.5\n" % (i, i) for i in range(500)),
        1000, {"v": "numeric"},
    ),
    "money_percent_codes": (
        _csv({"price": [f"${i:,}" for i in range(1000, 1100)], "rate": [f"{i}%" for i in range(100)],
              "sku": [f"AB-{i % 5}" for i in range(100)], "zip": ["00123", "00456"] * 50}), 100,
        {"price": "numeric", "rate": "numeric", "sku": "categorical", "zip": "categorical"},
    ),
    "reserved_and_quoted_names": (
        _csv({'a "q" col': _RNG.random(60), "it's": _RNG.random(60), "x;y": _RNG.random(60),
              "drop -- table (kg/m2)": _RNG.random(60), "value": _RNG.random(60), "select": list("abc") * 20}),
        60, {"x;y": "numeric", "select": "categorical"},
    ),
    "blank_and_case_clash_names": (b",A,a\n" + b"0,1,2\n1,3,5\n2,4,4\n" * 10, 30, {"column_1": "numeric", "a_2": "numeric"}),
    "very_long_names": (_csv({"Q" * 130: range(30), "b": range(30)}), 30, {"b": "numeric"}),
    "infinities": (_csv({"a": [1.0, np.inf, -np.inf, 2.0] * 20, "b": range(80)}), 80, {"a": "numeric"}),
    "huge_magnitudes": (_csv({"a": [1e308] * 5 + [1.0] * 5, "b": range(10)}), 10, {"a": "numeric"}),
    "sparse_over_sample_limit": (
        _csv({"g": list("ab") * 10_000, "v": [float(i) if i % 1000 == 0 else None for i in range(20_000)]}),
        20_000, {"v": "numeric"},
    ),
    "wide": (_csv({f"c{i}": _RNG.random(100) for i in range(200)}), 100, {"c0": "numeric"}),
    "million_rows": (
        _csv({"date": pd.date_range("2000-01-01", periods=1_000_000, freq="min"),
              "a": np.arange(1_000_000) % 97, "g": np.tile(list("abcde"), 200_000)}),
        1_000_000, {"date": "datetime", "a": "numeric"},
    ),
}
CASES["cp1252"] = (CASES["cp1252"], 20, {"city": "categorical"})
CASES["utf16"] = (CASES["utf16"], 40, {"temp": "numeric"})


def _assert_healthy(path: Path):
    payload = run_analysis_pipeline(str(path), path.name, use_llm=False)
    failed = {w.id: w.error_message for w in [*payload.kpis, *payload.charts] if w.status != "ok"}
    assert not failed
    payload.model_dump_json()
    assert generate_dashboard_pdf(payload).startswith(b"%PDF")
    return payload


@pytest.mark.parametrize("name", CASES)
def test_dataset_shape(name: str, tmp_path: Path):
    content, rows, types = CASES[name]
    path = tmp_path / f"{name}.csv"
    path.write_bytes(content)
    profile = _assert_healthy(path).profile
    assert profile.row_count == rows
    actual = {c.name: c.semantic_type for c in profile.columns}
    assert {k: actual[k] for k in types} == types


@pytest.mark.parametrize("small", [True, False])
def test_typed_parquet_including_nested_columns(small: bool, tmp_path: Path):
    n = 100 if small else 3000
    path = tmp_path / "typed.parquet"
    pd.DataFrame({
        "d": pd.date_range("2024-01-01", periods=n), "c": pd.Categorical(list("ab") * (n // 2)),
        "i": pd.array([1, None] * (n // 2), dtype="Int64"), "f": [True, None] * (n // 2),
        "nested": [[1, 2]] * n, "took": pd.to_timedelta(range(n), unit="s"),
    }).to_parquet(path)
    assert _assert_healthy(path).profile.row_count == n


def test_values_survive_loading(tmp_path: Path):
    """Truth checks: a run can report 'ok' while silently computing on the wrong values."""
    path = tmp_path / "truth.csv"
    path.write_text(
        "date,v,w,region\n" + "".join(
            f"{d:%d/%m/%Y},{'NaN' if i % 7 == 0 else i},{'N/A' if i % 11 == 0 else (i * i) % 31},{'NA' if i % 2 else 'EU'}\n"
            for i, d in enumerate(_DAYS)
        ),
        encoding="utf-8",
    )
    table, engine = load_dataset(path)
    profile = profile_dataframe(table, path.name, "csv", engine)
    cols = {c.name: c for c in profile.columns}
    truth = pd.DataFrame({
        "v": [np.nan if i % 7 == 0 else i for i in range(300)],
        "w": [np.nan if i % 11 == 0 else (i * i) % 31 for i in range(300)],
    })
    for name in ("v", "w"):
        assert cols[name].null_count == truth[name].isna().sum()
        assert cols[name].mean_val == pytest.approx(truth[name].mean(), abs=1e-3)
    assert profile.top_correlations[0].pearson_r == pytest.approx(truth.v.corr(truth.w), abs=1e-3)
    assert cols["region"].null_count == 0  # "NA" is a category here, not a missing value
    assert profile.date_range["max"].startswith(f"{_DAYS[-1]:%Y-%m-%d}")


def test_empty_file_is_rejected_with_a_reason(tmp_path: Path):
    path = tmp_path / "empty.csv"
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        run_analysis_pipeline(str(path), path.name, use_llm=False)


def test_api_serialises_extreme_values():
    client = TestClient(create_app())
    up = client.post("/api/datasets/upload", files={"file": ("x.csv", CASES["huge_magnitudes"][0], "text/csv")})
    res = client.post("/api/analyze?sync=true", json={"dataset_id": up.json()["dataset_id"], "use_llm": False})
    assert res.status_code == 200, res.text


_REAL = [f for folder in ("data", "data_combined") for f in sorted((PROJECT_ROOT / folder).rglob("*.csv"))]
# one of each kind is enough for the suite: smallest and largest per directory
_REAL_SAMPLE = sorted({
    pick(group, key=lambda f: f.stat().st_size)
    for d in {f.parent for f in _REAL}
    for group in [[f for f in _REAL if f.parent == d]]
    for pick in (min, max)
})


@pytest.mark.parametrize("path", _REAL_SAMPLE, ids=lambda p: p.name)
def test_delhi_weather_files(path: Path):
    profile = _assert_healthy(path).profile
    truth = pd.read_csv(path)
    for col in profile.columns:
        assert col.null_count == truth[col.name].isna().sum(), col.name
        if col.semantic_type == "numeric" and col.mean_val is not None:
            assert col.mean_val == pytest.approx(truth[col.name].mean(), abs=1e-3), col.name
