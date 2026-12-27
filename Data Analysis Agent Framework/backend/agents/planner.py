"""Planner / Router Node: builds universal deep DAG plans resilient to any CSV/Parquet schema."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime
from typing import Any

from backend.core.config import INTERNAL_ANALYSIS_GOAL, get_settings
from backend.core.schemas import (
    AnalysisPlan,
    ColumnProfile,
    DataProfile,
    NodeTrace,
    PlannedTask,
    is_restated,
    plain_name,
)
from backend.core.state import AnalysisGraphState


PLANNER_RECIPES = {
    "Robust KPI (duckdb_sql)": (
        'SELECT ROUND(MEDIAN("x"), 2) AS value, ROUND(QUANTILE_CONT("x", 0.95), 2) AS p95_val, '
        'ROUND(QUANTILE_CONT("x", 0.75) - QUANTILE_CONT("x", 0.25), 2) AS iqr_val FROM dataset WHERE "x" IS NOT NULL'
    ),
    "Skewness (duckdb_sql)": 'SELECT ROUND(SKEWNESS("x"), 2) AS value, ROUND(STDDEV_SAMP("x"), 2) AS std_val FROM dataset',
    "Monthly trend with n (duckdb_sql)": (
        "SELECT STRFTIME(\"t\", '%Y-%m') AS period, ROUND(AVG(\"x\"), 2) AS mean_value, "
        'ROUND(MEDIAN("x"), 2) AS median_value FROM dataset WHERE "t" IS NOT NULL GROUP BY 1 ORDER BY 1'
    ),
    "Groups with a minimum size (duckdb_sql)": (
        'SELECT CAST("g" AS VARCHAR) AS category, ROUND(MEDIAN("x"), 2) AS median_value FROM dataset '
        'WHERE "g" IS NOT NULL AND "x" IS NOT NULL GROUP BY 1 HAVING COUNT(*) >= 5 ORDER BY 2 DESC LIMIT 15'
    ),
    "Reproducible sample for box or scatter (duckdb_sql)": (
        'SELECT * FROM (SELECT CAST("g" AS VARCHAR) AS group_label, "x" AS value FROM dataset WHERE "x" IS NOT NULL) '
        "AS filtered USING SAMPLE reservoir(2000 ROWS) REPEATABLE (42)"
    ),
    "Spearman correlation (polars)": (
        "result = df.select(['x', 'y']).drop_nulls().select(pl.corr('x', 'y', method='spearman').alias('value'))"
    ),
}

PLANNER_SYSTEM_PROMPT = """You are a senior statistician and data analyst. Design an AnalysisPlan: a DAG of 4 to 8 tasks \
(at most 2 KPIs, 4-6 charts) that tells an analyst what is in this dataset and how far to trust it.

## Method
1. Read the column statistics first. Choose measures that carry information: skip constants, identifiers, \
codes and mostly-empty columns. Treat a numeric code (weather code, status code) as a category, never average it.
2. Match the statistic to the shape of the data:
   - Mean far from median, or many outliers: report median, IQR and percentiles (P05/P95), not just the mean.
   - Zero-heavy measures (rainfall, sales per day): report the share of zeros and the distribution of non-zero values.
   - Additive quantities (amounts, counts, rainfall) are summed per period; levels and rates (temperature, price, \
percentage) are averaged. Never sum a level.
3. Cover, where the columns allow: central tendency and spread; distribution shape; change over time and \
seasonality; comparison between groups with each group's size; association between measures; anomalies.
4. Over time, compare like with like. A first or last period that is only partly covered distorts totals and \
annual means, so return the observation count alongside and prefer rates or means for partial periods.
5. For correlation, Pearson measures linear association only. Use Spearman for skewed or outlier-heavy pairs. \
Skip pairs that are one quantity restated (a total and its component, the same value in two units).
6. Do not compare groups on averages alone when some groups are tiny; include n, and filter out groups with n < 5 \
when there are enough larger ones.
7. Titles state the measure, the statistic and the grouping ("Median price by region"). At most 140 characters.

## KPIs
The system already shows recent change, the most unusual month, what separates groups most, concentration, \
extreme records and the strongest correlation. Never repeat these, and never make a KPI that is only a count, \
sum, mean, median, minimum or maximum of a column. A KPI must answer a question specific to this subject \
(a rate, ratio, streak, threshold share or efficiency), or be left out.

## Execution contract (a task that breaks it is shown as failed)
- task_id is unique snake_case; depends_on lists only task_ids in this plan, with no cycles.
- target_columns holds exact column names from the profile.
- engine "duckdb_sql" needs sql_hint: ONE read-only SELECT/WITH on the table `dataset`. Always double-quote \
column names. Do not use the words REPLACE or SET, file functions, or JOINs without GROUP BY. Guard every \
division with NULLIF. Columns are already typed (numbers, timestamps, booleans); blanks are NULL.
- engine "polars" needs polars_hint: Python that assigns a DataFrame to `result`. The DataFrame is `df`. No \
imports. Only pl.DataFrame, pl.Series, pl.col, pl.lit, pl.when, pl.all, pl.len, pl.corr, pl.concat and the \
basic dtypes exist on `pl`; DataFrame and Series methods are available.
- Each query has 8 seconds and returns at most 5000 rows, so aggregate or sample.
- expected_unit is the unit of the returned value, taken from the profile; omit it for counts and correlations.

## Output shapes (column order matters)
- kpi: exactly one row, main figure aliased `value`. Optional context columns shown on the card: median_val, \
min_val, max_val, p95_val, iqr_val, outlier_pct, std_val.
- line / bar: first column is the x axis, up to 3 numeric columns after it share one y axis, so keep them in the \
same unit. Order time series by period.
- histogram: one numeric column of raw values. scatter: two numeric columns (x, y), at most 1000 rows.
- box: (group_label, value) rows of raw values. heatmap: (x, y, r) rows with r in [-1, 1].
- pie: (label, value), 8 slices or fewer, only for parts of a whole.

Use these task_ids when a task matches, so the narrative can read it: chart_trend (period, value), \
chart_annual_shift (year, annual_mean), chart_slice (category, value), chart_regime (tier, value).

## Recipes (replace "x", "y", "g", "t" with real column names)
""" + "\n".join(f"{name}: {code}" for name, code in PLANNER_RECIPES.items()) + """

Return only the plan, with planning_mode set to 'llm'."""


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sql_num(col: ColumnProfile) -> str:
    return f"TRY_CAST({_quote_ident(col.name)} AS DOUBLE)"


def _sql_ts(col: ColumnProfile) -> str:
    return f"TRY_CAST({_quote_ident(col.name)} AS TIMESTAMP)"


def _polars_num_expr(col: ColumnProfile) -> str:
    return f"pl.col({col.name!r}).cast(pl.Float64, strict=False)"


def _date_span_days(profile: DataProfile) -> float:
    if not profile.date_range:
        return 0.0
    try:
        d_min = datetime.fromisoformat(profile.date_range["min"].replace("Z", "+00:00"))
        d_max = datetime.fromisoformat(profile.date_range["max"].replace("Z", "+00:00"))
        return max(0.0, (d_max - d_min).total_seconds() / 86400.0)
    except Exception:
        return 365.0


def _score_column(col: ColumnProfile, focus_tokens: set[str]) -> tuple[int, float]:
    col_tokens = set(re.findall(r"[a-z0-9]+", col.name.lower()))
    overlap = len(focus_tokens & col_tokens)
    code_penalty = -1.5 if any(k in col.name.lower() for k in ("code", "id", "index", "year", "zip")) else 0.0
    variance_bonus = 1.5 if (col.std_val or 0.0) > 0 and col.cardinality > 10 else 0.5
    non_null_bonus = (100.0 - col.null_pct) / 100.0
    return (overlap, code_penalty + variance_bonus + non_null_bonus)


def _choose_columns(
    profile: DataProfile, focus: str
) -> tuple[ColumnProfile | None, list[ColumnProfile], list[ColumnProfile]]:
    focus_tokens = set(re.findall(r"[a-z0-9]+", focus.lower()))

    date_cols = [c for c in profile.columns if c.semantic_type == "datetime"]
    date_col = date_cols[0] if date_cols else None

    numeric_cols = [
        c for c in profile.columns if c.semantic_type == "numeric" and c.cardinality > 1 and (c.std_val or 0.0) >= 0
    ]
    if not numeric_cols:
        numeric_cols = [c for c in profile.columns if c.semantic_type == "numeric"]
    numeric_cols.sort(key=lambda c: _score_column(c, focus_tokens), reverse=True)

    cat_cols = [
        c
        for c in profile.columns
        if c.semantic_type in {"categorical", "boolean"} and 2 <= c.cardinality <= 40
    ]
    if not cat_cols:
        cat_cols = [
            c for c in profile.columns if c.semantic_type in {"categorical", "boolean", "text"} and c.cardinality >= 2
        ]
    cat_cols.sort(key=lambda c: _score_column(c, focus_tokens), reverse=True)

    return date_col, numeric_cols, cat_cols


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _fmt(expr: str) -> str:
    return f"FORMAT('{{:,.2f}}', CAST({expr} AS DOUBLE))"


def build_insight_kpis(profile: DataProfile) -> list[PlannedTask]:
    """Headline findings rather than column summaries. Each query returns text: `value` and `detail`."""
    date_col, numeric_cols, cat_cols = _choose_columns(profile, "")
    measures = [
        c for c in numeric_cols
        if c.cardinality > 1 and "code" not in re.findall(r"[a-z]+", c.name.lower())
        and c.name.lower() != "year"
        and max(abs(float(c.min_val or 0)), abs(float(c.max_val or 0))) < 1e150  # squares would overflow
    ]
    categories = [c for c in cat_cols if c.semantic_type != "text" and 2 <= c.cardinality <= 40]
    categories += [  # numeric codes (weather code, status code) are groupings, not quantities
        c for c in numeric_cols if "code" in re.findall(r"[a-z]+", c.name.lower()) and 2 <= c.cardinality <= 40
    ]
    rows = profile.row_count
    tasks: list[PlannedTask] = []

    def _add(task_id: str, title: str, objective: str, sql: str) -> None:
        tasks.append(PlannedTask(task_id=task_id, title=title, kind="kpi", objective=objective, sql_hint=sql))

    if measures and rows >= 20:
        col = measures[0]
        name = plain_name(col.name)
        said = name[:1].upper() + name[1:]
        x = _sql_num(col)
        unit = col.unit or ""
        words = col.name.lower()
        additive = any(k in words for k in (
            "sum", "rain", "precip", "total", "revenue", "sales", "amount", "count", "qty", "quantity", "units"))
        temperature = "°" in unit or "temp" in words
        # a percentage change only means something for quantities with a true zero
        ratio_scale = float(col.min_val or 0) >= 0 and not temperature
        agg = "SUM" if additive else "AVG"
        span = _date_span_days(profile)

        if date_col and span > 0:
            ts = _sql_ts(date_col)
            data = f"WITH d AS (SELECT {ts} AS t, {x} AS x FROM dataset WHERE {ts} IS NOT NULL AND {x} IS NOT NULL)"
            if span >= 14:
                days = 365 if span >= 730 else int(span // 2)
                if ratio_scale:
                    change = "PRINTF('%+.1f%%', (cur - prev) * 100.0 / NULLIF(ABS(prev), 0))"
                else:
                    change = f"CONCAT(PRINTF('%+.2f', cur - prev), {_literal(' ' + unit if unit else '')})"
                period = "12 months" if days == 365 else f"{days} days"
                kind = "Total" if additive else "Average"
                _add("kpi_change", f"Change in {name}",
                     f"The latest {period} compared with the {period} before.",
                     f"{data}, w AS (SELECT {agg}(CASE WHEN t > last - INTERVAL {days} DAY THEN x END) AS cur, "
                     f"{agg}(CASE WHEN t <= last - INTERVAL {days} DAY AND t > last - INTERVAL {2 * days} DAY THEN x END) AS prev "
                     f"FROM d, (SELECT MAX(t) AS last FROM d) AS e) "
                     f"SELECT COALESCE({change}, 'No comparison') AS value, "
                     f"CASE WHEN prev IS NULL THEN {_literal(f'There is no data for the {period} before, so {name} cannot be compared.')} "
                     f"ELSE CONCAT({_literal(f'{kind} {name} ')}, CASE WHEN cur > prev THEN 'went up' WHEN cur < prev THEN 'went down' "
                     f"ELSE 'did not change' END, {_literal(f' in the last {period}: ')}, {_fmt('cur')}, ' compared with ', "
                     f"{_fmt('prev')}, {_literal(f' in the {period} before.')}) END AS detail FROM w")
            if span >= 180:
                seasonal = span >= 1095
                baseline = "PARTITION BY MONTH(p)" if seasonal else ""
                usual = "what is usual for that month" if seasonal else "a usual month"
                _add("kpi_unusual", f"Most unusual month for {name}",
                     "The month furthest from what is usual" + (" for that time of year." if seasonal else "."),
                     f"{data}, m AS (SELECT DATE_TRUNC('month', t) AS p, {agg}(x) AS v, COUNT(*) AS n FROM d GROUP BY 1), "
                     f"f AS (SELECT * FROM m WHERE n >= 0.8 * (SELECT MEDIAN(n) FROM m)), "
                     f"b AS (SELECT p, v, AVG(v) OVER ({baseline}) AS usual FROM f), "
                     f"z AS (SELECT p, v, usual, STDDEV_SAMP(v - usual) OVER () AS sd FROM b) "
                     f"SELECT STRFTIME(p, '%b %Y') AS value, CONCAT({_literal(said + ' in ')}, STRFTIME(p, '%B %Y'), ' was ', "
                     f"CASE WHEN ABS(v - usual) >= 2 * sd THEN 'far ' ELSE '' END, "
                     f"CASE WHEN v >= usual THEN 'above' ELSE 'below' END, {_literal(' ' + usual + ': ')}, {_fmt('v')}, "
                     f"' against ', {_fmt('usual')}, '.') AS detail "
                     f"FROM z ORDER BY ABS(v - usual) DESC, p LIMIT 1")

        if categories:
            parts = " UNION ALL ".join(
                f"SELECT {_literal(plain_name(c.name))} AS factor, CAST({_quote_ident(c.name)} AS VARCHAR) AS grp, {x} AS x "
                f"FROM dataset WHERE {_quote_ident(c.name)} IS NOT NULL AND {x} IS NOT NULL"
                for c in categories[:4]
            )
            _add("kpi_driver", f"What makes {name} differ most",
                 "Of the groupings in the data, the one that accounts for the most difference between records.",
                 f"WITH base AS ({parts}), "
                 f"tot AS (SELECT factor, AVG(x) AS grand, VAR_POP(x) * COUNT(*) AS ss FROM base GROUP BY 1), "
                 f"g AS (SELECT factor, grp, COUNT(*) AS n, AVG(x) AS m FROM base GROUP BY 1, 2), "
                 f"e AS (SELECT g.factor, SUM(n * (m - grand) * (m - grand)) / NULLIF(MAX(ss), 0) AS eta, "
                 f"ARG_MAX(grp, m) FILTER (WHERE n >= 5) AS top, MAX(m) FILTER (WHERE n >= 5) AS top_m, "
                 f"ARG_MIN(grp, m) FILTER (WHERE n >= 5) AS low, MIN(m) FILTER (WHERE n >= 5) AS low_m "
                 f"FROM g JOIN tot ON g.factor = tot.factor GROUP BY g.factor) "
                 f"SELECT factor AS value, CONCAT(COALESCE(CONCAT('Comparing by ', factor, ': \"', top, "
                 f"{_literal(chr(34) + f' has the highest average {name} (')}, {_fmt('top_m')}, ') and \"', low, '\" the lowest (', "
                 f"{_fmt('low_m')}, '). '), 'The groups are too small to compare. '), "
                 f"CASE WHEN eta IS NULL THEN '' WHEN eta < 0.01 THEN 'This explains almost none of the differences between records.' "
                 f"WHEN eta < 0.06 THEN 'This explains only a small part of the differences between records.' "
                 f"WHEN eta < 0.14 THEN 'This explains a noticeable part of the differences between records.' "
                 f"ELSE 'This explains a large part of the differences between records.' END) AS detail "
                 f"FROM e ORDER BY eta DESC NULLS LAST, factor LIMIT 1")

        skewed = col.mean_val is not None and col.median_val is not None and col.mean_val > 1.2 * col.median_val
        if float(col.min_val or 0) >= 0 and not temperature and (additive or skewed):
            _add("kpi_concentration", f"How concentrated {name} is",
                 "Share of the total held by the largest tenth of rows.",
                 f"WITH r AS (SELECT {x} AS x, ROW_NUMBER() OVER (ORDER BY {x} DESC) AS rk, COUNT(*) OVER () AS n "
                 f"FROM dataset WHERE {x} IS NOT NULL) "
                 f", s AS (SELECT SUM(CASE WHEN rk <= CEIL(n * 0.1) THEN x END) * 100.0 / NULLIF(SUM(x), 0) AS share FROM r) "
                 f"SELECT COALESCE(PRINTF('%.0f%%', share), 'n/a') AS value, "
                 f"COALESCE(CONCAT('The largest 10% of records account for ', PRINTF('%.0f%%', share), "
                 f"{_literal(f' of all {name}. If every record were equal it would be 10%.')}), "
                 f"{_literal(f'There is no {name} to share out.')}) AS detail FROM s")

        spread = [c for c in measures[:8] if (c.q75_val or 0) > (c.q25_val or 0)]
        if spread:
            n = range(len(spread))
            quart = ", ".join(
                f"QUANTILE_CONT({_sql_num(c)}, 0.25) AS a{i}, QUANTILE_CONT({_sql_num(c)}, 0.75) AS b{i}"
                for i, c in enumerate(spread))
            flags = ", ".join(
                f"CASE WHEN {_sql_num(c)} < a{i} - 3 * (b{i} - a{i}) OR {_sql_num(c)} > b{i} + 3 * (b{i} - a{i}) "
                f"THEN 1 ELSE 0 END AS f{i}" for i, c in enumerate(spread))
            any_flag = "GREATEST(" + ", ".join([f"f{i}" for i in n] + ["0"]) + ")"
            worst = "GREATEST(" + ", ".join([f"SUM(f{i})" for i in n] + ["0"]) + ")"
            which = " ".join(f"WHEN SUM(f{i}) = {worst} THEN {_literal(plain_name(c.name))}" for i, c in enumerate(spread))
            _add("kpi_anomalies", "Records worth checking",
                 "Records with a value far higher or lower than is normal for that column.",
                 f"WITH q AS (SELECT {quart} FROM dataset), f AS (SELECT {flags} FROM dataset, q) "
                 f"SELECT FORMAT('{{:,}}', CAST(SUM({any_flag}) AS BIGINT)) AS value, "
                 f"CASE WHEN SUM({any_flag}) = 0 THEN 'No record has an unusually extreme value.' ELSE CONCAT("
                 f"FORMAT('{{:,}}', CAST(SUM({any_flag}) AS BIGINT)), ' records (', "
                 f"PRINTF('%.1f%%', SUM({any_flag}) * 100.0 / NULLIF(COUNT(*), 0)), "
                 f"') have unusually high or low values, most often in ', "
                 f"CASE {which} END, '.') END AS detail FROM f")

        by_name = {c.name: c for c in measures}
        pairs = [p for p in profile.top_correlations
                 if not is_restated(p) and p.col_a in by_name and p.col_b in by_name]
        # near-identical columns are usually derived from one another: prefer a link that says something
        pair = next((p for p in pairs if abs(p.pearson_r) < 0.95), pairs[0] if pairs else None)
        if pair:
            a, b = (_sql_num(by_name[pair.col_a]), _sql_num(by_name[pair.col_b]))
            one, two = plain_name(pair.col_a), plain_name(pair.col_b)
            higher = f"Records with higher {one} tend to have"
            none = f"No two measures move together in a meaningful way. The closest are {one} and {two}."
            _add("kpi_link", "Measures that move together",
                 "Whether a high value in one column usually comes with a high or low value in another. "
                 "It does not show that one causes the other.",
                 f"WITH c AS (SELECT CORR({a}, {b}) AS r FROM dataset) "
                 f"SELECT CASE WHEN ABS(r) >= 0.6 THEN 'Strong link' WHEN ABS(r) >= 0.3 THEN 'Moderate link' "
                 f"ELSE 'None found' END AS value, "
                 f"CASE WHEN ABS(r) >= 0.3 THEN CONCAT({_literal(higher + ' ')}, CASE WHEN r > 0 THEN 'higher' ELSE 'lower' END, "
                 f"{_literal(f' {two}.')}) ELSE {_literal(none)} END AS detail FROM c")

    # datasets without measures still have structure to report
    if len(tasks) < 3:
        for i, col in enumerate(categories[:2]):
            q = _quote_ident(col.name)
            _add(f"kpi_mix_{i}", f"Most common {plain_name(col.name)}",
                 "Most common value, and how evenly the rows are spread over the groups.",
                 f"WITH g AS (SELECT CAST({q} AS VARCHAR) AS name, COUNT(*) AS n FROM dataset WHERE {q} IS NOT NULL GROUP BY 1), "
                 f"s AS (SELECT name, n, n * 1.0 / NULLIF(SUM(n) OVER (), 0) AS p FROM g) "
                 f"SELECT ARG_MAX(name, n) AS value, CONCAT(ARG_MAX(name, n), {_literal(f' is the most common {plain_name(col.name)}, in ')}, "
                 f"PRINTF('%.0f%%', MAX(p) * 100), ' of records, out of ', COUNT(*), ' different values.') AS detail FROM s")
    if len(tasks) < 2:
        _add("kpi_records", "Records", "Number of rows in the file.",
             "SELECT COUNT(*) AS value, CONCAT('The file holds ', COUNT(*), ' records.') AS detail FROM dataset")
    return tasks[:6]


def build_explore_tasks(profile: DataProfile) -> list[PlannedTask]:
    """One chart per thing worth a look: each measure, each category, gaps and seasonality. Aggregates all rows."""
    date_col, numeric_cols, cat_cols = _choose_columns(profile, "")
    restated = {frozenset((p.col_a, p.col_b)) for p in profile.top_correlations if is_restated(p)}
    measures: list[ColumnProfile] = []
    codes: list[ColumnProfile] = []
    for col in numeric_cols:
        if col.cardinality < 2:
            continue
        if "code" in re.findall(r"[a-z]+", col.name.lower()):
            codes.append(col)
        elif not any(frozenset((col.name, other.name)) in restated for other in measures):
            measures.append(col)

    tasks: list[PlannedTask] = []

    def _add(task_id: str, title: str, chart_type: str, objective: str, columns: list[str], sql: str,
             unit: str | None = None) -> None:
        tasks.append(PlannedTask(
            task_id=task_id, title=title, kind="chart", chart_type=chart_type, objective=objective,
            target_columns=columns, sql_hint=sql, expected_unit=unit,
        ))

    for i, col in enumerate(measures[:8]):
        x = _sql_num(col)
        if col.cardinality <= 15:
            _add(f"explore_dist_{i}", f"How often each value occurs: {col.name}", "histogram",
                 "Number of rows at each distinct value.", [col.name],
                 f"SELECT {x} AS value, COUNT(*) AS frequency FROM dataset WHERE {x} IS NOT NULL GROUP BY 1 ORDER BY 1")
            continue
        _add(f"explore_dist_{i}", f"Distribution of {col.name}", "histogram",
             "Rows in each of 30 equal-width ranges. A long tail means the mean overstates the typical value.",
             [col.name],
             f"WITH v AS (SELECT {x} AS x FROM dataset WHERE {x} IS NOT NULL), "
             f"r AS (SELECT MIN(x) AS lo, (MAX(x) - MIN(x)) / 30 AS w FROM v), "
             f"b AS (SELECT LEAST(FLOOR((x - lo) / NULLIF(w, 0)), 29) AS bin, lo, w FROM v, r) "
             f"SELECT lo + (bin + 0.5) * w AS bin_center, COUNT(*) AS frequency, w AS bin_width "
             f"FROM b GROUP BY bin, lo, w ORDER BY 1")

    categories = [c for c in cat_cols if c.semantic_type != "text"] + codes
    for i, col in enumerate(categories[:4]):
        q = _quote_ident(col.name)
        _add(f"explore_count_{i}", f"Rows by {col.name}", "bar",
             "How many rows fall in each group; groups past the 12 largest are combined as Other.", [col.name],
             f"WITH g AS (SELECT CAST({q} AS VARCHAR) AS name, COUNT(*) AS n FROM dataset WHERE {q} IS NOT NULL GROUP BY 1), "
             f"r AS (SELECT name, n, ROW_NUMBER() OVER (ORDER BY n DESC, name) AS rk FROM g) "
             f"SELECT CASE WHEN rk <= 12 THEN name ELSE 'Other' END AS category, CAST(SUM(n) AS BIGINT) AS frequency "
             f"FROM r GROUP BY 1 ORDER BY MIN(rk)")

    span_days = _date_span_days(profile)
    if date_col and measures and span_days > 0:
        ts = _sql_ts(date_col)
        unit, fmt = ("month", "%Y-%m") if span_days >= 400 else ("day", "%Y-%m-%d") if span_days >= 20 else ("hour", "%Y-%m-%d %H:00")
        for i, col in enumerate(measures[1:5]):
            x = _sql_num(col)
            _add(f"explore_trend_{i}", f"{col.name} by {unit}", "line",
                 f"Mean and median per {unit}. A gap between them points to skew or outliers in that period.",
                 [date_col.name, col.name],
                 f"SELECT STRFTIME(DATE_TRUNC('{unit}', {ts}), '{fmt}') AS period, ROUND(AVG({x}), 2) AS mean_value, "
                 f"ROUND(MEDIAN({x}), 2) AS median_value FROM dataset WHERE {ts} IS NOT NULL AND {x} IS NOT NULL "
                 f"GROUP BY 1 ORDER BY 1", col.unit)
        if span_days >= 700:
            x = _sql_num(measures[0])
            _add("explore_season", f"Season by year: mean {measures[0].name}", "heatmap",
                 "Read across for the seasonal cycle and down for change between years.",
                 [date_col.name, measures[0].name],
                 f"SELECT STRFTIME({ts}, '%m') AS month, STRFTIME({ts}, '%Y') AS year, ROUND(AVG({x}), 2) AS mean_value "
                 f"FROM dataset WHERE {ts} IS NOT NULL AND {x} IS NOT NULL GROUP BY 1, 2 ORDER BY 2, 1",
                 measures[0].unit)

    if any(c.null_count for c in profile.columns):
        tasks.append(PlannedTask(
            task_id="explore_missing", title="Missing values by column", kind="chart", chart_type="bar",
            objective="Share of rows with no value. Results for these columns rest on the remaining rows.",
            engine="polars",
            polars_hint=(
                "rows = [{'column': c, 'missing_pct': round(df[c].null_count() / max(1, df.height) * 100.0, 2)} "
                "for c in df.columns if df[c].null_count() > 0]\n"
                "result = pl.DataFrame(rows).sort('missing_pct', descending=True).head(15)"
            ),
        ))
    return tasks


def build_deterministic_plan(profile: DataProfile, goal: str = INTERNAL_ANALYSIS_GOAL) -> AnalysisPlan:
    """Build a deep, schema-resilient DAG across DuckDB SQL and Polars for any CSV or Parquet dataset."""
    date_col, numeric_cols, cat_cols = _choose_columns(profile, goal)
    tasks: list[PlannedTask] = []

    primary = numeric_cols[0] if numeric_cols else None
    secondary = numeric_cols[1] if len(numeric_cols) > 1 else None
    tertiary = numeric_cols[2] if len(numeric_cols) > 2 else secondary
    cat_primary = cat_cols[0] if cat_cols else None
    cat_secondary = cat_cols[1] if len(cat_cols) > 1 else None
    span_days = _date_span_days(profile)

    tasks += build_insight_kpis(profile)

    # 5. Chart 1: Adaptive Temporal Trend (Monthly/Daily/Hourly based on span_days)
    if date_col and primary:
        ts_expr = _sql_ts(date_col)
        p_expr = _sql_num(primary)
        if span_days >= 400:
            trunc_unit, fmt_str = "month", "%Y-%m"
        elif span_days >= 20:
            trunc_unit, fmt_str = "day", "%Y-%m-%d"
        else:
            trunc_unit, fmt_str = "hour", "%Y-%m-%d %H:00"

        tasks.append(
            PlannedTask(
                task_id="chart_trend",
                title=f"{primary.name} over time, by {trunc_unit}",
                kind="chart",
                chart_type="line",
                objective=f"Average per {trunc_unit} with a 3-period rolling average. Click Highest in the legend to add the maximum.",
                engine="duckdb_sql",
                target_columns=[date_col.name, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=(
                    f"WITH agg AS ("
                    f"  SELECT STRFTIME(DATE_TRUNC('{trunc_unit}', {ts_expr}), '{fmt_str}') AS period, "
                    f"  AVG({p_expr}) AS raw_avg, "
                    f"  MAX({p_expr}) AS max_value "
                    f"  FROM dataset WHERE {ts_expr} IS NOT NULL AND {p_expr} IS NOT NULL "
                    f"  GROUP BY 1"
                    f") "
                    f"SELECT period, "
                    f"ROUND(raw_avg, 2) AS avg_value, "
                    f"ROUND(AVG(raw_avg) OVER (ORDER BY period ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2) AS rolling_3p_avg, "
                    f"ROUND(max_value, 2) AS peak_value "
                    f"FROM agg ORDER BY period"
                ),
            )
        )
    elif date_col and cat_primary:
        ts_expr = _sql_ts(date_col)
        tasks.append(
            PlannedTask(
                task_id="chart_trend",
                title="Record Volume Over Time",
                kind="chart",
                chart_type="line",
                objective="Count records per time bucket.",
                engine="duckdb_sql",
                target_columns=[date_col.name],
                depends_on=[],
                sql_hint=(
                    f"SELECT STRFTIME(DATE_TRUNC('month', {ts_expr}), '%Y-%m') AS period, "
                    f"COUNT(*) AS record_count "
                    f"FROM dataset WHERE {ts_expr} IS NOT NULL GROUP BY 1 ORDER BY 1"
                ),
            )
        )

    # 6. Chart 2: Period-over-Period Shift (Annual if >=400d, else Weekday or Secondary Category)
    if date_col and primary and span_days >= 400:
        ts_expr = _sql_ts(date_col)
        p_expr = _sql_num(primary)
        tasks.append(
            PlannedTask(
                task_id="chart_annual_shift",
                title=f"{primary.name} by year",
                kind="chart",
                chart_type="bar",
                objective="Yearly mean, and the level that 90% of values stay below (P90).",
                engine="duckdb_sql",
                target_columns=[date_col.name, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=(
                    f"SELECT STRFTIME({ts_expr}, '%Y') AS year, "
                    f"ROUND(AVG({p_expr}), 2) AS annual_mean, "
                    f"ROUND(QUANTILE_CONT({p_expr}, 0.90), 2) AS annual_p90, "
                    f"COUNT(*) AS n_obs "
                    f"FROM dataset WHERE {ts_expr} IS NOT NULL AND {p_expr} IS NOT NULL "
                    f"GROUP BY 1 ORDER BY 1"
                ),
            )
        )
    elif date_col and primary:
        ts_expr = _sql_ts(date_col)
        p_expr = _sql_num(primary)
        tasks.append(
            PlannedTask(
                task_id="chart_annual_shift",
                title=f"{primary.name} by day of the week",
                kind="chart",
                chart_type="bar",
                objective="Mean for each weekday, and the level that 90% of values stay below (P90).",
                engine="duckdb_sql",
                target_columns=[date_col.name, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=(
                    f"SELECT STRFTIME({ts_expr}, '%w-%a') AS weekday, "
                    f"ROUND(AVG({p_expr}), 2) AS mean_value, "
                    f"ROUND(QUANTILE_CONT({p_expr}, 0.90), 2) AS p90_value "
                    f"FROM dataset WHERE {ts_expr} IS NOT NULL AND {p_expr} IS NOT NULL "
                    f"GROUP BY 1 ORDER BY 1"
                ),
            )
        )

    # 7. Chart 3: Categorical Breakdown OR Seasonal Monthly Cycle
    if cat_primary and primary:
        c_q = _quote_ident(cat_primary.name)
        p_expr = _sql_num(primary)
        tasks.append(
            PlannedTask(
                task_id="chart_slice",
                title=f"{primary.name} by {cat_primary.name}",
                kind="chart",
                chart_type="bar",
                objective=f"Mean and median for each {cat_primary.name}, largest groups first. Hover for group sizes.",
                engine="duckdb_sql",
                target_columns=[cat_primary.name, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=(
                    f"SELECT CAST({c_q} AS VARCHAR) AS category, "
                    f"ROUND(AVG({p_expr}), 2) AS avg_value, "
                    f"ROUND(MEDIAN({p_expr}), 2) AS median_value, "
                    f"COUNT(*) AS record_count "
                    f"FROM dataset WHERE {c_q} IS NOT NULL AND TRIM(CAST({c_q} AS VARCHAR)) <> '' "
                    f"AND {p_expr} IS NOT NULL "
                    f"GROUP BY 1 ORDER BY record_count DESC LIMIT 15"
                ),
            )
        )
    elif date_col and primary:
        ts_expr = _sql_ts(date_col)
        p_expr = _sql_num(primary)
        tasks.append(
            PlannedTask(
                task_id="chart_slice",
                title=f"{primary.name} by month of the year",
                kind="chart",
                chart_type="bar",
                objective="Average, highest and lowest value for each calendar month.",
                engine="duckdb_sql",
                target_columns=[date_col.name, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=(
                    f"SELECT STRFTIME({ts_expr}, '%m') AS month_num, "
                    f"ROUND(AVG({p_expr}), 2) AS avg_value, "
                    f"ROUND(MAX({p_expr}), 2) AS max_value, "
                    f"ROUND(MIN({p_expr}), 2) AS min_value "
                    f"FROM dataset WHERE {ts_expr} IS NOT NULL AND {p_expr} IS NOT NULL "
                    f"GROUP BY 1 ORDER BY 1"
                ),
            )
        )
    elif cat_primary:
        c_q = _quote_ident(cat_primary.name)
        tasks.append(
            PlannedTask(
                task_id="chart_slice",
                title=f"Top Categories in {cat_primary.name}",
                kind="chart",
                chart_type="bar",
                objective=f"Count record frequency across top {cat_primary.name} values.",
                engine="duckdb_sql",
                target_columns=[cat_primary.name],
                depends_on=[],
                sql_hint=(
                    f"SELECT CAST({c_q} AS VARCHAR) AS category, COUNT(*) AS record_count "
                    f"FROM dataset WHERE {c_q} IS NOT NULL AND TRIM(CAST({c_q} AS VARCHAR)) <> '' "
                    f"GROUP BY 1 ORDER BY 2 DESC LIMIT 15"
                ),
            )
        )

    # 8. Chart 4: Multivariate Correlation Heatmap (Polars)
    corr_cols = [c.name for c in numeric_cols[:8]]
    if len(corr_cols) >= 2:
        col_by_name = {c.name: c for c in numeric_cols}
        cast_exprs = ", ".join(f"{_polars_num_expr(col_by_name[c])}.alias({c!r})" for c in corr_cols)
        tasks.append(
            PlannedTask(
                task_id="chart_corr_matrix",
                title="Which measures move together",
                kind="chart",
                chart_type="heatmap",
                objective="Near 1: the two rise together. Near -1: one falls as the other rises. Near 0: no clear link.",
                engine="polars",
                target_columns=corr_cols,
                depends_on=[],
                polars_hint=(
                    f"cols = {corr_cols!r}\n"
                    f"clean = df.select([{cast_exprs}])\n"
                    f"rows = []\n"
                    f"for ca in cols:\n"
                    f"    for cb in cols:\n"
                    f"        r = 0.0\n"
                    f"        try:\n"
                    f"            val = clean.select(pl.corr(ca, cb)).item()\n"
                    f"            if val is not None and val == val:\n"
                    f"                r = round(float(val), 3)\n"
                    f"        except Exception:\n"
                    f"            r = 0.0\n"
                    f"        rows.append({{'x': ca, 'y': cb, 'r': r}})\n"
                    f"result = pl.DataFrame(rows)"
                ),
            )
        )

    # 9. Chart 5: Strongest Correlated Joint Scatter (Polars)
    pair_a = primary
    pair_b = secondary
    best = next((p for p in profile.top_correlations if not is_restated(p)), None)
    if best:
        by_name = {c.name: c for c in numeric_cols}
        if best.col_a in by_name and best.col_b in by_name and best.col_a != best.col_b:
            pair_a, pair_b = by_name[best.col_a], by_name[best.col_b]
    if pair_a and pair_b and pair_a.name != pair_b.name:
        pa_pl = _polars_num_expr(pair_a)
        pb_pl = _polars_num_expr(pair_b)
        tasks.append(
            PlannedTask(
                task_id="chart_relationship",
                title=f"{pair_a.name} compared with {pair_b.name}",
                kind="chart",
                chart_type="scatter",
                objective="Each point is a row. Look for a slope, clusters or lone points.",
                engine="polars",
                target_columns=[pair_a.name, pair_b.name],
                depends_on=[],
                expected_unit=pair_b.unit,
                polars_hint=(
                    f"sub = df.select([{pa_pl}.alias({pair_a.name!r}), {pb_pl}.alias({pair_b.name!r})]).drop_nulls()\n"
                    f"if sub.height > 1000:\n"
                    f"    step = max(1, sub.height // 1000)\n"
                    f"    sub = sub.gather_every(step)\n"
                    f"result = sub"
                ),
            )
        )

    # 10. Chart 6: Grouped Distribution Boxplot Spread (DuckDB SQL)
    if primary and (cat_primary or date_col):
        p_expr = _sql_num(primary)
        if cat_primary:
            c_q = _quote_ident(cat_primary.name)
            g_expr = f"CAST({c_q} AS VARCHAR)"
            g_title = cat_primary.name
            g_col = cat_primary.name
            sql_box = (
                f"WITH top_g AS ("
                f"  SELECT {g_expr} AS grp FROM dataset WHERE {g_expr} IS NOT NULL "
                f"  GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 12"
                f") "
                f"SELECT {g_expr} AS group_label, {p_expr} AS value "
                f"FROM dataset WHERE {p_expr} IS NOT NULL AND {g_expr} IN (SELECT grp FROM top_g)"
            )
        else:
            ts_expr = _sql_ts(date_col)  # type: ignore[arg-type]
            g_expr = f"STRFTIME({ts_expr}, '%m')"
            g_title = "Month"
            g_col = date_col.name  # type: ignore[union-attr]
            sql_box = (
                f"SELECT {g_expr} AS group_label, {p_expr} AS value "
                f"FROM dataset WHERE {p_expr} IS NOT NULL AND {ts_expr} IS NOT NULL"
            )
        if profile.row_count > 2000:
            sql_box = f"SELECT * FROM ({sql_box}) AS filtered USING SAMPLE reservoir(2000 ROWS) REPEATABLE (42)"
        tasks.append(
            PlannedTask(
                task_id="chart_box_spread",
                title=f"Range of {primary.name} by {g_title}",
                kind="chart",
                chart_type="box",
                objective="The box holds the middle half of values, the line is the median, dots are outliers.",
                engine="duckdb_sql",
                target_columns=[g_col, primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=sql_box,
            )
        )
    elif primary:
        p_expr = _sql_num(primary)
        tasks.append(
            PlannedTask(
                task_id="chart_box_spread",
                title=f"Value Spread: {primary.name}",
                kind="chart",
                chart_type="box",
                objective=f"Inspect quartiles and outliers of {primary.name}.",
                engine="duckdb_sql",
                target_columns=[primary.name],
                depends_on=[],
                expected_unit=primary.unit,
                sql_hint=f"SELECT {p_expr} AS value FROM dataset WHERE {p_expr} IS NOT NULL LIMIT 2500",
            )
        )

    # 11. Chart 7: Quartile Regime Segmentation OR Histogram / Categorical Share
    if primary and tertiary and primary.name != tertiary.name:
        p_expr = _sql_num(primary)
        t_expr = _sql_num(tertiary)
        tasks.append(
            PlannedTask(
                task_id="chart_regime",
                title=f"{tertiary.name} from lowest to highest {primary.name}",
                kind="chart",
                chart_type="bar",
                objective=f"Rows split into four equal tiers of {primary.name}; bars show {tertiary.name} in each.",
                engine="duckdb_sql",
                target_columns=[primary.name, tertiary.name],
                depends_on=[],
                expected_unit=tertiary.unit,
                sql_hint=(
                    f"WITH tiered AS ("
                    f"  SELECT NTILE(4) OVER (ORDER BY {p_expr}) AS q_num, "
                    f"  {t_expr} AS target_val "
                    f"  FROM dataset WHERE {p_expr} IS NOT NULL AND {t_expr} IS NOT NULL"
                    f") "
                    f"SELECT CASE q_num "
                    f"  WHEN 1 THEN 'Q1 (Lowest)' "
                    f"  WHEN 2 THEN 'Q2 (Low-Mid)' "
                    f"  WHEN 3 THEN 'Q3 (Mid-High)' "
                    f"  ELSE 'Q4 (Highest)' END AS regime, "
                    f"ROUND(AVG(target_val), 2) AS avg_value, "
                    f"ROUND(MAX(target_val), 2) AS max_value "
                    f"FROM tiered GROUP BY q_num ORDER BY q_num"
                ),
            )
        )
    elif cat_primary:
        c_q = _quote_ident(cat_primary.name)
        tasks.append(
            PlannedTask(
                task_id="chart_share",
                title=f"Proportional Mix: {cat_primary.name}",
                kind="chart",
                chart_type="pie",
                objective=f"Show proportional share across top {cat_primary.name} categories.",
                engine="duckdb_sql",
                target_columns=[cat_primary.name],
                depends_on=[],
                sql_hint=(
                    f"SELECT CAST({c_q} AS VARCHAR) AS category, COUNT(*) AS record_count "
                    f"FROM dataset WHERE {c_q} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 8"
                ),
            )
        )

    if cat_secondary and not primary:
        c2_q = _quote_ident(cat_secondary.name)
        tasks.append(
            PlannedTask(
                task_id="chart_secondary_cat",
                title=f"Top Categories in {cat_secondary.name}",
                kind="chart",
                chart_type="bar",
                objective=f"Compare frequency across {cat_secondary.name}.",
                engine="duckdb_sql",
                target_columns=[cat_secondary.name],
                depends_on=[],
                sql_hint=(
                    f"SELECT CAST({c2_q} AS VARCHAR) AS category, COUNT(*) AS record_count "
                    f"FROM dataset WHERE {c2_q} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12"
                ),
            )
        )

    # Guarantee minimum 3 tasks even for 1-column non-numeric datasets
    if len(tasks) < 3 and len(profile.columns) > 0:
        filled = next((c for c in profile.columns if c.cardinality > 0), None)
        if filled and not any(t.kind == "chart" for t in tasks):
            first_col = _quote_ident(filled.name)
            tasks.append(
                PlannedTask(
                    task_id="chart_fallback_freq",
                    title=f"Top Values in {filled.name}",
                    kind="chart",
                    chart_type="bar",
                    objective=f"Count top values in {filled.name}.",
                    engine="duckdb_sql",
                    target_columns=[filled.name],
                    depends_on=[],
                    sql_hint=(
                        f"SELECT CAST({first_col} AS VARCHAR) AS category, COUNT(*) AS count "
                        f"FROM dataset WHERE {first_col} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12"
                    ),
                )
            )
        while len(tasks) < 3:
            idx = len(tasks) + 1
            tasks.append(
                PlannedTask(
                    task_id=f"chart_schema_nulls_{idx}",
                    title="Column Non-Null Coverage",
                    kind="chart",
                    chart_type="bar",
                    objective="Inspect row completeness across dataset.",
                    engine="polars",
                    target_columns=[],
                    depends_on=[],
                    polars_hint=(
                        "rows = [{'column': c, 'non_null_pct': round((df.height - int(df[c].null_count())) / max(1, df.height) * 100.0, 2)} for c in df.columns[:15]]\n"
                        "result = pl.DataFrame(rows)"
                    ),
                )
            )

    tasks = tasks[:12]
    tasks += build_explore_tasks(profile)
    return AnalysisPlan(
        goal=goal,
        planning_mode="deterministic",
        tasks=tasks,
        rationale=(
            f"Generated {len(tasks)}-task deep analytical DAG across DuckDB SQL and Polars "
            f"targeting {primary.name if primary else (cat_primary.name if cat_primary else 'dataset records')}."
        ),
    )


def _try_llm_plan(profile: DataProfile, goal: str, model_name: str) -> AnalysisPlan | None:
    try:
        from langchain_openai import ChatOpenAI
    except Exception:
        return None

    col_summary = [
        {
            "name": c.name,
            "semantic_type": c.semantic_type,
            "unit": c.unit,
            "cardinality": c.cardinality,
            "null_pct": c.null_pct,
            "min": c.min_val,
            "max": c.max_val,
            "mean": c.mean_val,
            "std": c.std_val,
            "q25": c.q25_val,
            "median": c.median_val,
            "q75": c.q75_val,
            "zero_pct": c.zero_pct,
            "outlier_pct": c.outlier_pct,
            "p95": c.p95_val,
        }
        for c in profile.columns[:30]
    ]
    user_prompt = (
        f"Directive: {goal}\n"
        f"Dataset: {profile.dataset_name} ({profile.row_count} rows)\n"
        f"Date range: {profile.date_range}\n"
        f"Top correlations: {profile.top_correlations[:5]}\n"
        f"Data quality warnings: {profile.quality_warnings}\n"
        f"Columns: {col_summary}"
    )
    try:
        llm = ChatOpenAI(model=model_name, temperature=0.0, timeout=15)
        structured = llm.with_structured_output(AnalysisPlan)
        plan = structured.invoke(
            [
                {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ]
        )
        if isinstance(plan, AnalysisPlan) and 3 <= len(plan.tasks) <= 12:
            plan.planning_mode = "llm"
            taken = {t.task_id for t in plan.tasks}
            computed = build_insight_kpis(profile) + build_explore_tasks(profile)
            plan.tasks = [t for t in computed if t.task_id not in taken] + plan.tasks
            return plan
    except Exception:
        return None
    return None


def planner_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Planner / Router Node."""
    t0 = time.perf_counter()
    settings = get_settings()
    profile = state["profile"]
    goal = state.get("goal") or INTERNAL_ANALYSIS_GOAL
    use_llm = state.get("use_llm", settings.use_llm) and bool(os.getenv("OPENAI_API_KEY"))

    plan = _try_llm_plan(profile, goal, settings.llm_model) if use_llm else None
    if plan is None:
        plan = build_deterministic_plan(profile, goal)

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="planner",
            status="completed",
            latency_ms=latency_ms,
            detail=f"Planned {len(plan.tasks)} deep analytical DAG tasks ({plan.planning_mode}).",
        )
    )
    return {
        "plan": plan,
        "retry_count": 0,
        "repair_instructions": {},
        "node_traces": traces,
    }
