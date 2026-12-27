"""Security and resource-limit tests for the DuckDB SQL and Pandas sandboxes."""

from __future__ import annotations

import pandas as pd
import pytest

from backend.core.sandbox import (
    SandboxSecurityError,
    SandboxTimeoutError,
    execute_duckdb_sql,
    execute_pandas_snippet,
    execute_polars_snippet,
)


@pytest.fixture
def sample_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "city": ["Delhi", "Delhi", "Mumbai", "Mumbai"],
            "temperature (°C)": [18.5, 32.0, 29.5, 31.0],
            "rain (mm)": [0.0, 12.4, 5.1, 0.0],
        }
    )


def test_duckdb_allows_readonly_select_and_logs_row_count(sample_df: pd.DataFrame):
    res = execute_duckdb_sql(
        sample_df,
        'SELECT city, ROUND(AVG("temperature (°C)"), 2) AS avg_temp FROM dataset GROUP BY city ORDER BY city',
        max_rows=1,
    )
    assert res.row_count == 2
    assert res.truncated is True
    assert len(res.records) == 1
    assert res.records[0]["city"] == "Delhi"
    assert res.records[0]["avg_temp"] == 25.25


@pytest.mark.parametrize(
    "bad_sql",
    [
        "DROP TABLE dataset",
        "DELETE FROM dataset",
        "INSERT INTO dataset VALUES ('X', 1, 1)",
        "COPY (SELECT * FROM dataset) TO 'evil.csv'",
        "PRAGMA version",
        "ATTACH 'evil.db' AS e",
        "SELECT * FROM read_csv_auto('secret.csv')",
        "SELECT 1; DROP TABLE dataset",
    ],
)
def test_duckdb_blocks_writes_and_external_access(sample_df: pd.DataFrame, bad_sql: str):
    with pytest.raises(SandboxSecurityError):
        execute_duckdb_sql(sample_df, bad_sql)


def test_duckdb_enforces_timeout():
    big_df = pd.DataFrame({"x": list(range(2000))})
    # Cross-join 2000 x 2000 x 2000 takes well over 0.1s and gets interrupted
    slow_sql = "SELECT COUNT(*) AS c FROM dataset a, dataset b, dataset c"
    with pytest.raises(SandboxTimeoutError):
        execute_duckdb_sql(big_df, slow_sql, timeout_seconds=0.1)


def test_pandas_sandbox_executes_safe_code_and_blocks_escapes(sample_df: pd.DataFrame):
    res = execute_pandas_snippet(
        sample_df,
        "result = df.groupby('city', as_index=False)['temperature (°C)'].mean()",
    )
    assert res.row_count == 2
    assert set(res.columns) == {"city", "temperature (°C)"}


@pytest.mark.parametrize(
    "bad_code",
    [
        "import os\nresult = 1",
        "from pathlib import Path\nresult = 1",
        "open('hack.txt', 'w').write('x')\nresult = 1",
        "result = df.to_csv('out.csv')",
        "result = ().__class__.__bases__",
        "result = __import__('os').name",
    ],
)
def test_pandas_sandbox_blocks_disallowed_ast(sample_df: pd.DataFrame, bad_code: str):
    with pytest.raises(SandboxSecurityError):
        execute_pandas_snippet(sample_df, bad_code)


def test_pandas_sandbox_enforces_timeout(sample_df: pd.DataFrame):
    with pytest.raises(SandboxTimeoutError):
        execute_pandas_snippet(sample_df, "while True:\n    pass", timeout_seconds=0.4)


def test_polars_sandbox_executes_and_blocks_escapes(sample_df: pd.DataFrame):
    res = execute_polars_snippet(
        sample_df,
        "result = df.group_by('city').agg(pl.col('temperature (°C)').mean().alias('avg_temp')).sort('city')",
    )
    assert res.row_count == 2
    assert res.records[0]["city"] == "Delhi"
    assert res.records[0]["avg_temp"] == 25.25

    for bad_code in [
        "result = df.write_parquet('out.parquet')",
        "import os\nresult = 1",
        "result = df.__class__",
    ]:
        with pytest.raises(SandboxSecurityError):
            execute_polars_snippet(sample_df, bad_code)

    with pytest.raises(SandboxTimeoutError):
        execute_polars_snippet(sample_df, "while True:\n    pass", timeout_seconds=0.3)
