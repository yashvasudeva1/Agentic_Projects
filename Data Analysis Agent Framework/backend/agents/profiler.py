"""Profiler Node: uses Polars for large datasets and computes deep statistical & correlation profiles."""

from __future__ import annotations

import csv
import io
import math
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import polars as pl

from backend.core.config import get_settings
from backend.core.schemas import ColumnProfile, CorrelationPair, DataProfile, NodeTrace, SemanticType
from backend.core.state import AnalysisGraphState

_UNIT_PATTERN = re.compile(r"\(([^()]{1,24})\)\s*$")

# Every column is typed once, here, so the profiler, SQL and Polars tasks all see the same values.
_MISSING = ["na", "n/a", "#n/a", "nan", "null", "none", "-", "--", "?"]
_TEXT_MISSING = ["n/a", "#n/a", "nan", "null"]  # "NA"/"None" can be real categories
_NUMBER = r"^[+-]?\s?[$€£₹¥]?\s?[+-]?((\d{1,3}(,\d{2,3})+|\d+)(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s?%?$|^[+-]?(?i:inf|infinity)$"
_EURO_NUMBER = r"^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?$"
_ID_TOKENS = {"id", "zip", "zipcode", "pincode", "postal", "phone"}
_DATE_FORMATS = [  # month-first precedes day-first, so it wins a genuinely ambiguous column
    d + t
    for d in (
        "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y", "%m-%d-%Y", "%d-%m-%Y", "%d.%m.%Y",
        "%m/%d/%y", "%d/%m/%y", "%d %b %Y", "%d-%b-%Y", "%b %d, %Y", "%d %B %Y", "%B %d, %Y",
    )
    for t in ("", " %H:%M", " %H:%M:%S")
]


def _parse_dates(s: pl.Series) -> tuple[pl.Series, str] | None:
    """Parse a string column with the single format that reads the most values (>80%)."""
    norm = (
        s.str.replace(r"(\d)T(\d)", "${1} ${2}")
        .str.replace(r"(\d{2}:\d{2}(:\d{2})?)(\.\d+)?\s?(Z|[+-]\d{2}:?\d{2})?$", "${1}")  # keep local wall time
        .str.replace(r"^(\d{4}-\d{1,2})$", "${1}-01")
        .str.replace(r"^([A-Za-z]{3,9})[ -](\d{4})$", "01 ${1} ${2}")
    )
    total = norm.len() - norm.null_count()

    def _try(values: pl.Series, fmt: str) -> pl.Series:
        if "%Y" in fmt:  # %Y would happily read "24" as the year 24
            values = values.to_frame("v").select(pl.when(pl.col("v").str.contains(r"\d{4}")).then(pl.col("v"))).to_series()
        return values.str.to_datetime(format=fmt, strict=False, time_unit="us")

    sample = norm.drop_nulls().gather_every(max(1, total // 200))
    best: tuple[pl.Series, str] | None = None
    best_count = int(total * 0.8)
    for fmt in _DATE_FORMATS:
        try:
            if _try(sample, fmt).drop_nulls().len() <= sample.len() * 0.5:
                continue
            parsed = _try(norm, fmt)
        except pl.exceptions.PolarsError:
            continue
        count = parsed.len() - parsed.null_count()
        if count > best_count:
            best, best_count = (parsed, fmt), count
    return best


def _type_string_column(s: pl.Series, separator: str, notes: list[str]) -> pl.Series:
    s = s.str.strip_chars()
    s = s.set(s == "", None)
    low = s.str.to_lowercase()
    values = s.set(low.is_in(_MISSING), None)
    present = values.drop_nulls()
    if present.len() == 0:
        return values
    if present.str.to_lowercase().is_in(["true", "false"]).all():
        return (values.str.to_lowercase() == "true").alias(s.name)

    if not _ID_TOKENS & set(re.findall(r"[a-z]+", s.name.lower())):
        euro = (
            separator != ","
            and present.str.contains(",").any()
            and present.str.contains(_EURO_NUMBER).mean() >= 0.85
        )
        pattern = _EURO_NUMBER if euro else _NUMBER
        matches = present.str.contains(pattern)
        # leading zeros mark codes (zip, account numbers), not quantities
        if matches.mean() >= 0.85 and not present.str.contains(r"^[+-]?0\d").any():
            clean = values.set(~values.str.contains(pattern), None)
            if euro:
                clean = clean.str.replace_all(".", "", literal=True).str.replace(",", ".", literal=True)
            clean = clean.str.replace_all(r"[$€£₹¥,%\s]", "")
            nums = clean.cast(pl.Float64, strict=False)
            if not clean.str.contains(r"[.eE]").any():
                ints = clean.cast(pl.Int64, strict=False)
                if ints.null_count() == nums.null_count():
                    nums = ints
            _note_dropped(notes, s.name, present.len() - (nums.len() - nums.null_count()), "numbers")
            return nums

    found = _parse_dates(values)
    if found:
        parsed, fmt = found
        _note_dropped(notes, s.name, present.len() - (parsed.len() - parsed.null_count()), "dates")
        if fmt.startswith("%m/") and present.str.contains(r"^(0?[1-9]|1[0-2])/(0?[1-9]|1[0-2])/").all():
            notes.append(f"Column '{s.name}' has ambiguous dates; read as month/day/year.")
        return parsed.alias(s.name)
    return s.set(low.is_in(_TEXT_MISSING), None)


def _note_dropped(notes: list[str], column: str, count: int, kind: str) -> None:
    if count > 0:
        notes.append(f"Column '{column}': {count:,} values are not {kind} and were treated as missing.")


def _normalize(df: pl.DataFrame, separator: str, notes: list[str]) -> pl.DataFrame:
    # DuckDB identifiers are case-insensitive and cannot be empty
    names: list[str] = []
    seen: set[str] = set()
    for i, raw in enumerate(df.columns):
        base = name = raw.strip() or f"column_{i + 1}"
        n = 1
        while name.lower() in seen:
            n += 1
            name = f"{base}_{n}"
        seen.add(name.lower())
        names.append(name)

    out: list[pl.Series] = []
    for name, s in zip(names, df.get_columns()):
        s = s.alias(name)
        dtype = s.dtype
        if dtype.is_integer() and _ID_TOKENS & set(re.findall(r"[a-z]+", name.lower())):
            s = s.cast(pl.Utf8)
        if dtype in (pl.Categorical, pl.Enum, pl.Null):
            s = s.cast(pl.Utf8)
        elif dtype == pl.Duration:
            s = s.dt.total_milliseconds() / 1000.0
        elif dtype.is_nested() or dtype in (pl.Binary, pl.Time, pl.Object):
            s = pl.Series(name, [None if v is None else str(v) for v in s.to_list()], dtype=pl.Utf8)
        elif dtype == pl.Datetime and dtype.time_zone:
            s = s.dt.replace_time_zone(None)
        elif dtype.is_decimal():
            s = s.cast(pl.Float64)

        if s.dtype == pl.Utf8:
            s = _type_string_column(s, separator, notes)
        if s.dtype.is_float():
            bad = s.is_infinite().sum()
            if bad:
                notes.append(f"Column '{name}': {bad:,} infinite values were treated as missing.")
            s = s.set(s.is_nan() | s.is_infinite(), None)
        out.append(s)
    return pl.DataFrame(out)


def _read_csv(file_path: Path, notes: list[str]) -> tuple[pl.DataFrame, str]:
    data = file_path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16").encode("utf-8")
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            data = data.decode("cp1252", errors="replace").encode("utf-8")
            notes.append("File is not UTF-8; it was decoded as Windows-1252.")
    if not data.removeprefix(b"\xef\xbb\xbf").strip():
        raise ValueError("The file is empty: there is no header row to analyse.")

    header = data.split(b"\n", 1)[0].decode("utf-8-sig").strip("\r")
    separator = max(",;\t|", key=lambda d: len(next(csv.reader([header], delimiter=d), [])))
    # Read as text: type inference on a prefix silently drops values that differ later in the file.
    options: dict[str, Any] = {"separator": separator, "infer_schema": False}
    try:
        return pl.read_csv(io.BytesIO(data), **options), separator
    except pl.exceptions.ComputeError:
        df = pl.read_csv(io.BytesIO(data), truncate_ragged_lines=True, **options)
        notes.append("Some rows had more fields than the header; the extra fields were ignored.")
        return df, separator


def load_dataset(path: str | Path, notes: list[str] | None = None) -> tuple[pl.DataFrame | pd.DataFrame, str]:
    """Load CSV/Parquet with typed columns; Polars for large datasets (or Parquet), Pandas for small CSVs."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Dataset not found: {file_path}")

    settings = get_settings()
    suffix = file_path.suffix.lower()
    notes = [] if notes is None else notes

    if suffix in {".parquet", ".pq"}:
        return _normalize(pl.read_parquet(file_path), ",", notes), "polars"

    if suffix == ".csv":
        raw, separator = _read_csv(file_path, notes)
        pl_df = _normalize(raw, separator, notes)
        if file_path.stat().st_size >= settings.polars_bytes_threshold or pl_df.height >= settings.polars_row_threshold:
            return pl_df, "polars"
        return pl_df.to_pandas(), "pandas"

    raise ValueError(f"Unsupported file format '{suffix}'. Only .csv and .parquet are supported.")


def _extract_unit(col_name: str) -> str | None:
    match = _UNIT_PATTERN.search(col_name.strip())
    if not match:
        return None
    candidate = match.group(1).strip()
    if candidate.lower() in {"iso8601", "wmo code"}:
        return None
    return candidate


def _json_scalar(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (float, np.floating)):
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, 4)
    if isinstance(val, (int, np.integer)):
        return int(val)
    if isinstance(val, (bool, np.bool_)):
        return bool(val)
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


def _compute_top_correlations(
    pl_df: pl.DataFrame, numeric_cols: list[str]
) -> list[CorrelationPair]:
    cols = numeric_cols[:10]
    pairs: list[CorrelationPair] = []
    if len(cols) < 2 or pl_df.height < 3:
        return pairs

    clean = pl_df.select([pl.col(c).cast(pl.Float64, strict=False) for c in cols])
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            ca, cb = cols[i], cols[j]
            try:
                r_val = clean.select(pl.corr(ca, cb)).item()
                if r_val is not None and not math.isnan(float(r_val)) and not math.isinf(float(r_val)):
                    pairs.append(CorrelationPair(col_a=ca, col_b=cb, pearson_r=round(float(r_val), 4)))
            except Exception:
                continue

    pairs.sort(key=lambda p: abs(p.pearson_r), reverse=True)
    return pairs[:12]


def profile_dataframe(
    table: pl.DataFrame | pd.DataFrame,
    dataset_name: str,
    file_format: str,
    engine_used: str = "polars",
    load_notes: list[str] | None = None,
) -> DataProfile:
    """Compute deep statistical profile, outlier counts, date ranges, and pairwise correlations."""
    pl_df = table if isinstance(table, pl.DataFrame) else pl.from_pandas(table, nan_to_null=True)
    row_count = int(pl_df.height)
    col_count = int(pl_df.width)
    columns: list[ColumnProfile] = []
    warnings: list[str] = list(load_notes or [])
    date_range: dict[str, str] | None = None
    numeric_cols_for_corr: list[str] = []

    if row_count == 0:
        warnings.append("The file has column names but no data, so there is nothing to summarise.")

    if 0 < row_count <= 250_000:
        dup_count = row_count - int(pl_df.unique().height)
        if dup_count > 0:
            warnings.append(f"{dup_count:,} records ({dup_count / row_count * 100:.1f}%) appear more than once.")

    for col_name in pl_df.columns:
        col_str = str(col_name)
        s = pl_df[col_name]
        dtype = s.dtype
        null_count = int(s.null_count())
        non_null = s.drop_nulls()

        null_pct = round((null_count / row_count * 100.0) if row_count > 0 else 0.0, 2)
        cardinality = int(non_null.n_unique())
        unit = _extract_unit(col_str)
        samples = [_json_scalar(v) for v in non_null.head(4).to_list()]

        semantic_type: SemanticType = "text"
        parsed_dt: pl.Series | None = None
        parsed_num: pl.Series | None = None

        if dtype == pl.Boolean:
            semantic_type = "boolean"
        elif dtype.is_numeric():
            semantic_type = "numeric"
            parsed_num = non_null.cast(pl.Float64, strict=False).drop_nulls()
        elif dtype in (pl.Date, pl.Datetime):
            semantic_type = "datetime"
            parsed_dt = non_null
        elif non_null.len() > 0 and (cardinality <= 50 or cardinality / non_null.len() < 0.35):
            semantic_type = "categorical"

        min_val = None
        max_val = None
        mean_val = None
        median_val = None
        std_val = None
        q25_val = None
        q75_val = None
        p05_val = None
        p95_val = None
        zero_pct = None
        outlier_count = 0
        outlier_pct = 0.0

        if semantic_type == "numeric" and parsed_num is not None and parsed_num.len() > 0:
            min_val = _json_scalar(parsed_num.min())
            max_val = _json_scalar(parsed_num.max())
            mean_raw = parsed_num.mean()
            median_raw = parsed_num.median()
            std_raw = parsed_num.std(ddof=0) if parsed_num.len() > 1 else 0.0
            q25_raw = parsed_num.quantile(0.25)
            q75_raw = parsed_num.quantile(0.75)
            p05_raw = parsed_num.quantile(0.05)
            p95_raw = parsed_num.quantile(0.95)

            mean_val = round(float(mean_raw), 4) if mean_raw is not None else None
            median_val = round(float(median_raw), 4) if median_raw is not None else None
            std_val = round(float(std_raw), 4) if std_raw is not None else 0.0
            q25_val = round(float(q25_raw), 4) if q25_raw is not None else None
            q75_val = round(float(q75_raw), 4) if q75_raw is not None else None
            p05_val = round(float(p05_raw), 4) if p05_raw is not None else None
            p95_val = round(float(p95_raw), 4) if p95_raw is not None else None

            zero_count = int((parsed_num == 0.0).sum())
            zero_pct = round(zero_count / parsed_num.len() * 100.0, 2)

            if q25_raw is not None and q75_raw is not None:
                iqr = float(q75_raw) - float(q25_raw)
                if iqr > 0:
                    lo = float(q25_raw) - 1.5 * iqr
                    hi = float(q75_raw) + 1.5 * iqr
                    outlier_count = int(((parsed_num < lo) | (parsed_num > hi)).sum())
                    outlier_pct = round(outlier_count / row_count * 100.0, 2) if row_count > 0 else 0.0

            if cardinality > 1 and (std_val or 0.0) > 0:
                numeric_cols_for_corr.append(col_str)
        elif semantic_type == "datetime" and parsed_dt is not None and parsed_dt.len() > 0:
            d_min = _json_scalar(parsed_dt.min())
            d_max = _json_scalar(parsed_dt.max())
            min_val = d_min
            max_val = d_max
            if date_range is None and d_min and d_max:
                date_range = {"column": col_str, "min": str(d_min), "max": str(d_max)}

        if null_pct >= 15.0:
            warnings.append(f"{null_pct:.1f}% of records have no value for '{col_str}'.")
        if row_count > 1 and cardinality <= 1:
            warnings.append(f"'{col_str}' is the same in every record, so it cannot explain any difference.")
        if outlier_pct >= 5.0:
            warnings.append(
                f"'{col_str}' has {outlier_count:,} unusually high or low values ({outlier_pct:.1f}% of records)."
            )

        columns.append(
            ColumnProfile(
                name=col_str,
                dtype=str(dtype),
                semantic_type=semantic_type,
                unit=unit,
                null_count=null_count,
                null_pct=null_pct,
                cardinality=cardinality,
                sample_values=samples,
                min_val=min_val,
                max_val=max_val,
                mean_val=mean_val,
                median_val=median_val,
                std_val=std_val,
                q25_val=q25_val,
                q75_val=q75_val,
                p05_val=p05_val,
                p95_val=p95_val,
                zero_pct=zero_pct,
                outlier_count=outlier_count,
                outlier_pct=outlier_pct,
            )
        )

    top_correlations = _compute_top_correlations(pl_df, numeric_cols_for_corr)
    fmt = "parquet" if file_format.lower() in {"parquet", "pq"} else "csv"
    eng = "polars" if engine_used == "polars" else "pandas"
    return DataProfile(
        dataset_name=dataset_name,
        file_format=fmt,
        engine_used=eng,
        row_count=row_count,
        column_count=col_count,
        columns=columns,
        date_range=date_range,
        top_correlations=top_correlations,
        quality_warnings=warnings[:12],
    )


def profiler_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Profiler Node."""
    t0 = time.perf_counter()
    dataset_path = Path(state["dataset_path"])
    dataset_name = state.get("dataset_name") or dataset_path.name
    load_notes: list[str] = []
    table, engine_used = load_dataset(dataset_path, load_notes)
    file_format = dataset_path.suffix.lstrip(".").lower() or "csv"
    profile = profile_dataframe(
        table, dataset_name=dataset_name, file_format=file_format, engine_used=engine_used, load_notes=load_notes
    )
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="profiler",
            status="completed",
            latency_ms=latency_ms,
            detail=(
                f"Profiled {profile.row_count:,} rows x {profile.column_count} columns via "
                f"{profile.engine_used} ({len(profile.top_correlations)} correlation pairs)."
            ),
        )
    )
    return {
        "profile": profile,
        "node_traces": traces,
    }
