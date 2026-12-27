"""Restricted execution sandbox for deterministic DuckDB SQL, Polars, and Pandas calculations."""

from __future__ import annotations

import ast
import math
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import polars as pl


class SandboxSecurityError(ValueError):
    """Raised when SQL or Python code violates sandbox read-only constraints."""


class SandboxTimeoutError(TimeoutError):
    """Raised when sandbox execution exceeds the configured timeout."""


_FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE|ATTACH|DETACH|COPY|EXPORT|IMPORT|"
    r"INSTALL|LOAD|PRAGMA|SET|CALL|VACUUM|MERGE|REPLACE|GRANT|REVOKE|EXECUTE|PREPARE"
    r")\b",
    re.IGNORECASE,
)

_FORBIDDEN_SQL_FUNCTIONS = re.compile(
    r"\b("
    r"read_csv|read_csv_auto|read_parquet|read_json|read_json_auto|read_text|read_blob|"
    r"glob|http_get|getenv|system|parquet_scan|csv_scan"
    r")\s*\(",
    re.IGNORECASE,
)

# one pass over literals, identifiers and comments, so quotes inside one never open another
_SQL_TOKENS = re.compile(r"""('(?:[^']|'')*'|"(?:[^"]|"")*")|--[^\n]*|/\*[\s\S]*?\*/""")

_FORBIDDEN_PY_CALLS = {
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "input",
    "breakpoint",
    "exit",
    "quit",
}

_FORBIDDEN_IO_METHODS = {
    "to_csv",
    "to_parquet",
    "to_json",
    "to_pickle",
    "to_excel",
    "to_sql",
    "read_csv",
    "read_parquet",
    "read_sql",
    "read_ipc",
    "scan_csv",
    "scan_parquet",
    "scan_ipc",
    "write_csv",
    "write_parquet",
    "write_json",
    "write_ipc",
    "sink_parquet",
    "sink_csv",
    "sink_ipc",
    "system",
    "popen",
}


@dataclass
class SandboxResult:
    columns: list[str]
    records: list[dict[str, Any]]
    row_count: int
    truncated: bool
    latency_ms: float


def _strip_sql_comments(sql: str) -> str:
    return _SQL_TOKENS.sub(lambda m: m.group(1) or " ", sql).strip()


def mask_sql_quoted(sql: str) -> str:
    """Blank string literals and quoted identifiers so keyword/operator checks only see SQL."""
    return _SQL_TOKENS.sub(lambda m: m.group(1)[0] * 2 if m.group(1) else " ", sql)


def validate_sql_readonly(sql: str) -> str:
    """Validate that SQL is a single read-only SELECT/WITH query over the `dataset` view."""
    if not sql or not sql.strip():
        raise SandboxSecurityError("SQL query cannot be empty.")

    cleaned = _strip_sql_comments(sql)
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    unquoted = mask_sql_quoted(cleaned)
    if ";" in unquoted:
        raise SandboxSecurityError("Multiple SQL statements are prohibited in the sandbox.")

    upper_head = cleaned.lstrip().upper()
    if not (upper_head.startswith("SELECT") or upper_head.startswith("WITH")):
        raise SandboxSecurityError("Only read-only SELECT or WITH queries are permitted.")

    match = _FORBIDDEN_SQL_PATTERN.search(unquoted)
    if match:
        raise SandboxSecurityError(f"Prohibited SQL keyword in sandbox: {match.group(1).upper()}")

    fn_match = _FORBIDDEN_SQL_FUNCTIONS.search(unquoted)
    if fn_match:
        raise SandboxSecurityError(
            f"External/file SQL function '{fn_match.group(1)}' is prohibited in sandbox."
        )
    return cleaned


def _json_safe_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (pd.Timestamp,)):
        return val.isoformat()
    if hasattr(val, "isoformat") and not isinstance(val, (str, bytes)):
        try:
            return val.isoformat()
        except Exception:
            pass
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating, float)):
        fval = float(val)
        if math.isnan(fval) or math.isinf(fval):
            return None
        return fval
    if isinstance(val, (np.bool_, bool)):
        return bool(val)
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    return val


def _table_to_sandbox_result(
    table: pd.DataFrame | pl.DataFrame, max_rows: int, latency_ms: float
) -> SandboxResult:
    if isinstance(table, pl.DataFrame):
        total_rows = int(table.height)
        truncated = total_rows > max_rows
        sliced = table.head(max_rows)
        columns = [str(c) for c in sliced.columns]
        records = [
            {str(k): _json_safe_value(v) for k, v in row.items()}
            for row in sliced.to_dicts()
        ]
        return SandboxResult(
            columns=columns,
            records=records,
            row_count=total_rows,
            truncated=truncated,
            latency_ms=round(latency_ms, 2),
        )

    total_rows = int(len(table))
    truncated = total_rows > max_rows
    sliced = table.head(max_rows)
    columns = [str(c) for c in sliced.columns]
    records = [
        {str(k): _json_safe_value(v) for k, v in row.items()}
        for row in sliced.to_dict(orient="records")
    ]
    return SandboxResult(
        columns=columns,
        records=records,
        row_count=total_rows,
        truncated=truncated,
        latency_ms=round(latency_ms, 2),
    )


def execute_duckdb_sql(
    df: pd.DataFrame | pl.DataFrame,
    sql: str,
    timeout_seconds: float = 8.0,
    max_rows: int = 5000,
) -> SandboxResult:
    """Execute a validated read-only DuckDB SQL query over `dataset` (Pandas or zero-copy Polars)."""
    cleaned_sql = validate_sql_readonly(sql)
    t0 = time.perf_counter()

    con = duckdb.connect(database=":memory:")
    timed_out = False

    def _interrupt() -> None:
        nonlocal timed_out
        timed_out = True
        try:
            con.interrupt()
        except Exception:
            pass

    timer = threading.Timer(timeout_seconds, _interrupt)
    timer.daemon = True
    try:
        con.register("dataset", df)
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        timer.start()
        result_pl = con.execute(cleaned_sql).pl()
    except Exception as exc:
        if timed_out:
            raise SandboxTimeoutError(
                f"DuckDB query exceeded {timeout_seconds:.1f}s timeout."
            ) from exc
        raise
    finally:
        timer.cancel()
        try:
            con.close()
        except Exception:
            pass

    if timed_out:
        raise SandboxTimeoutError(f"DuckDB query exceeded {timeout_seconds:.1f}s timeout.")

    latency_ms = (time.perf_counter() - t0) * 1000.0
    return _table_to_sandbox_result(result_pl, max_rows=max_rows, latency_ms=latency_ms)


def validate_python_ast(code: str) -> ast.Module:
    """AST-validate a Pandas/Polars snippet so imports, file I/O, network, and dunder escapes are blocked."""
    if not code or not code.strip():
        raise SandboxSecurityError("Python code snippet cannot be empty.")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Syntax error in code snippet: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef)):
            raise SandboxSecurityError(
                f"Disallowed Python construct '{type(node).__name__}' in sandbox."
            )
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SandboxSecurityError(
                f"Disallowed dunder attribute access '{node.attr}' in sandbox."
            )
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise SandboxSecurityError(
                f"Disallowed dunder identifier '{node.id}' in sandbox."
            )
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_PY_CALLS:
                raise SandboxSecurityError(
                    f"Disallowed builtin call '{node.func.id}' in sandbox."
                )
            if isinstance(node.func, ast.Attribute) and node.func.attr in _FORBIDDEN_IO_METHODS:
                raise SandboxSecurityError(
                    f"Disallowed I/O method '{node.func.attr}' in sandbox."
                )
    return tree


# Backwards-compatible alias for tests/callers
validate_pandas_ast = validate_python_ast


class _SafePandasNamespace:
    DataFrame = pd.DataFrame
    Series = pd.Series
    to_datetime = staticmethod(pd.to_datetime)
    to_numeric = staticmethod(pd.to_numeric)
    cut = staticmethod(pd.cut)
    qcut = staticmethod(pd.qcut)
    concat = staticmethod(pd.concat)
    merge = staticmethod(pd.merge)
    isna = staticmethod(pd.isna)
    notna = staticmethod(pd.notna)
    isnull = staticmethod(pd.isnull)
    notnull = staticmethod(pd.notnull)


class _SafePolarsNamespace:
    DataFrame = pl.DataFrame
    Series = pl.Series
    Expr = pl.Expr
    col = staticmethod(pl.col)
    lit = staticmethod(pl.lit)
    when = staticmethod(pl.when)
    all = staticmethod(pl.all)
    len = staticmethod(pl.len)
    corr = staticmethod(pl.corr)
    concat = staticmethod(pl.concat)
    Int64 = pl.Int64
    Float64 = pl.Float64
    Utf8 = pl.Utf8
    Boolean = pl.Boolean
    Date = pl.Date
    Datetime = pl.Datetime


class _SafeNumpyNamespace:
    nan = np.nan
    inf = np.inf
    mean = staticmethod(np.mean)
    median = staticmethod(np.median)
    std = staticmethod(np.std)
    percentile = staticmethod(np.percentile)
    quantile = staticmethod(np.quantile)
    where = staticmethod(np.where)
    log = staticmethod(np.log)
    sqrt = staticmethod(np.sqrt)
    abs = staticmethod(np.abs)
    round = staticmethod(np.round)


_SAFE_BUILTINS = {
    "len": len,
    "min": min,
    "max": max,
    "sum": sum,
    "abs": abs,
    "round": round,
    "sorted": sorted,
    "enumerate": enumerate,
    "zip": zip,
    "range": range,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "any": any,
    "all": all,
    "isinstance": isinstance,
    "None": None,
    "True": True,
    "False": False,
}


def _run_python_sandbox(
    code: str,
    env: dict[str, Any],
    timeout_seconds: float,
    max_rows: int,
) -> SandboxResult:
    compiled = compile(validate_python_ast(code), "<dataframe_sandbox>", "exec")
    deadline = time.perf_counter() + timeout_seconds
    outcome: dict[str, Any] = {}

    def _trace(frame, event, arg):
        if time.perf_counter() > deadline:
            raise SandboxTimeoutError(f"Sandbox snippet exceeded {timeout_seconds:.1f}s timeout.")
        return _trace

    def _worker() -> None:
        t0 = time.perf_counter()
        sys.settrace(_trace)
        try:
            exec(compiled, env, env)
            out = env.get("result")
            if out is None:
                raise ValueError("Snippet must assign a DataFrame, Series, or scalar to `result`.")
            if isinstance(out, pl.LazyFrame):
                out_table: pd.DataFrame | pl.DataFrame = out.collect()
            elif isinstance(out, pl.DataFrame):
                out_table = out
            elif isinstance(out, pl.Series):
                out_table = out.to_frame()
            elif isinstance(out, pd.Series):
                out_table = out.reset_index()
            elif isinstance(out, pd.DataFrame):
                out_table = out
            elif isinstance(out, dict):
                out_table = pl.DataFrame([out])
            else:
                out_table = pl.DataFrame([{"value": out}])
            latency_ms = (time.perf_counter() - t0) * 1000.0
            outcome["status"] = "ok"
            outcome["result"] = _table_to_sandbox_result(
                out_table, max_rows=max_rows, latency_ms=latency_ms
            )
        except SandboxTimeoutError as exc:
            outcome["status"] = "timeout"
            outcome["error"] = exc
        except Exception as exc:
            outcome["status"] = "err"
            outcome["error"] = RuntimeError(f"{type(exc).__name__}: {exc}")
        finally:
            sys.settrace(None)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds + 0.1)

    if thread.is_alive() or outcome.get("status") == "timeout":
        raise SandboxTimeoutError(f"Sandbox snippet exceeded {timeout_seconds:.1f}s timeout.")
    if outcome.get("status") == "err":
        raise outcome["error"]
    if "result" not in outcome:
        raise RuntimeError("Sandbox worker exited without output.")
    return outcome["result"]


def execute_pandas_snippet(
    df: pd.DataFrame | pl.DataFrame,
    code: str,
    timeout_seconds: float = 8.0,
    max_rows: int = 5000,
) -> SandboxResult:
    """Execute an AST-validated Pandas snippet in an isolated namespace with deadline timeout."""
    pdf = df.to_pandas() if isinstance(df, pl.DataFrame) else df.copy(deep=True)
    env: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "df": pdf,
        "pd": _SafePandasNamespace(),
        "np": _SafeNumpyNamespace(),
        "result": None,
    }
    return _run_python_sandbox(code, env=env, timeout_seconds=timeout_seconds, max_rows=max_rows)


def execute_polars_snippet(
    df: pd.DataFrame | pl.DataFrame,
    code: str,
    timeout_seconds: float = 8.0,
    max_rows: int = 5000,
) -> SandboxResult:
    """Execute an AST-validated Polars snippet in an isolated namespace with deadline timeout."""
    pl_df = df.clone() if isinstance(df, pl.DataFrame) else pl.from_pandas(df, nan_to_null=True)
    env: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "df": pl_df,
        "pl": _SafePolarsNamespace(),
        "np": _SafeNumpyNamespace(),
        "result": None,
    }
    return _run_python_sandbox(code, env=env, timeout_seconds=timeout_seconds, max_rows=max_rows)
