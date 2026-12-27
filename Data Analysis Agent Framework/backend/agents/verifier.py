"""Verifier / Critic Node: validates analytics outputs against plan and profile with capped retry loop."""

from __future__ import annotations

import math
import re
import time
from typing import Any

from backend.core.config import get_settings
from backend.core.sandbox import mask_sql_quoted
from backend.core.schemas import (
    AnalysisPlan,
    DataProfile,
    NodeTrace,
    PlannedTask,
    TaskExecutionResult,
    VerificationIssue,
    VerificationReport,
)
from backend.core.state import AnalysisGraphState

_JOIN_PATTERN = re.compile(r"\bJOIN\b", re.IGNORECASE)
_GROUP_BY_PATTERN = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_LIMIT_PATTERN = re.compile(r"\bLIMIT\b", re.IGNORECASE)
_DIVISION_PATTERN = re.compile(r"/\s*(?!NULLIF\b|CASE\b)[A-Za-z0-9_\"\.\(\)]+", re.IGNORECASE)


def verify_task_result(
    task: PlannedTask,
    result: TaskExecutionResult,
    profile: DataProfile,
) -> list[VerificationIssue]:
    """Run deterministic data integrity and semantic checks on a task result."""
    issues: list[VerificationIssue] = []

    if result.status == "error":
        issues.append(
            VerificationIssue(
                task_id=task.task_id,
                check_name="execution_error",
                severity="error",
                message=result.error_message or "Task failed during sandbox execution.",
                repair_hint="execution_error: simplify query or verify column types",
            )
        )
        return issues

    # 1. Empty slice check
    if result.row_count == 0 or len(result.records) == 0:
        issues.append(
            VerificationIssue(
                task_id=task.task_id,
                check_name="empty_slice",
                severity="error",
                message=f"Task '{task.title}' produced an empty result slice (0 rows).",
                repair_hint="empty_slice: broaden filter or fallback to non-null aggregate",
            )
        )
        return issues

    # 2. Division by zero / null-only / non-finite check
    if result.engine == "duckdb_sql" and _DIVISION_PATTERN.search(mask_sql_quoted(result.query_or_code)):
        if "NULLIF" not in result.query_or_code.upper() and "CASE" not in result.query_or_code.upper():
            issues.append(
                VerificationIssue(
                    task_id=task.task_id,
                    check_name="division_by_zero",
                    severity="warning",
                    message=f"SQL division detected without explicit NULLIF/CASE zero guard in '{task.title}'.",
                    repair_hint="division_by_zero: wrap denominator in NULLIF(..., 0)",
                )
            )

    if task.kind == "kpi":
        if result.kpi_value is None or (
            isinstance(result.kpi_value, float) and (math.isnan(result.kpi_value) or math.isinf(result.kpi_value))
        ):
            issues.append(
                VerificationIssue(
                    task_id=task.task_id,
                    check_name="division_by_zero",
                    severity="error",
                    message=f"KPI '{task.title}' resolved to null/NaN/Inf.",
                    repair_hint="division_by_zero: avoid zero denominator or all-null slice",
                )
            )
    else:
        # Check if all numeric columns in records are entirely null
        if result.columns and result.records:
            all_null_cols = [
                col
                for col in result.columns
                if all(rec.get(col) is None for rec in result.records)
            ]
            if len(all_null_cols) == len(result.columns):
                issues.append(
                    VerificationIssue(
                        task_id=task.task_id,
                        check_name="null_only",
                        severity="error",
                        message=f"All output columns in '{task.title}' contain only NULL values.",
                        repair_hint="empty_slice: filter out NULLs before aggregation",
                    )
                )

    # 3. Unit mismatch check
    col_units = {
        c.name: c.unit
        for c in profile.columns
        if c.name in task.target_columns and c.unit is not None
    }
    distinct_units = set(col_units.values())
    if task.kind == "kpi" and len(distinct_units) > 1:
        issues.append(
            VerificationIssue(
                task_id=task.task_id,
                check_name="unit_mismatch",
                severity="error",
                message=(
                    f"Task '{task.title}' combines incompatible units ({', '.join(sorted(distinct_units))}) "
                    "in a single scalar KPI."
                ),
                repair_hint="unit_mismatch: compute KPI on a single unit-consistent column",
            )
        )
    elif task.expected_unit and col_units and task.expected_unit not in distinct_units:
        issues.append(
            VerificationIssue(
                task_id=task.task_id,
                check_name="unit_mismatch",
                severity="warning",
                message=(
                    f"Expected unit '{task.expected_unit}' differs from source column units "
                    f"({', '.join(sorted(distinct_units))})."
                ),
            )
        )

    # 4. Ungrouped join / row explosion check
    if result.engine == "duckdb_sql" and _JOIN_PATTERN.search(result.query_or_code):
        has_group_by = bool(_GROUP_BY_PATTERN.search(result.query_or_code))
        has_limit = bool(_LIMIT_PATTERN.search(result.query_or_code))
        if not has_group_by and (result.row_count > profile.row_count or not has_limit):
            issues.append(
                VerificationIssue(
                    task_id=task.task_id,
                    check_name="ungrouped_join",
                    severity="error",
                    message=f"Ungrouped JOIN detected in '{task.title}' risking Cartesian row expansion.",
                    repair_hint="ungrouped_join: add GROUP BY or bounded LIMIT",
                )
            )

    if profile.row_count > 0 and result.row_count > max(profile.row_count * 1.5, 5000):
        issues.append(
            VerificationIssue(
                task_id=task.task_id,
                check_name="row_explosion",
                severity="error",
                message=f"Output row count ({result.row_count}) exceeds dataset size ({profile.row_count}).",
                repair_hint="ungrouped_join: aggregate or limit output rows",
            )
        )

    return issues


def run_verifier(
    plan: AnalysisPlan,
    results: dict[str, TaskExecutionResult],
    profile: DataProfile,
    retry_count: int,
    max_retries: int,
) -> tuple[VerificationReport, dict[str, str]]:
    """Verify all tasks in the plan and prepare repair instructions for any error-level failures."""
    all_issues: list[VerificationIssue] = []
    verified_ids: list[str] = []
    failed_ids: list[str] = []
    repairs: dict[str, str] = {}

    for task in plan.tasks:
        res = results.get(task.task_id)
        if res is None:
            issue = VerificationIssue(
                task_id=task.task_id,
                check_name="missing_result",
                severity="error",
                message=f"No execution result recorded for task '{task.task_id}'.",
                repair_hint="execution_error: re-run task",
            )
            all_issues.append(issue)
            failed_ids.append(task.task_id)
            repairs[task.task_id] = issue.repair_hint or "re-run"
            continue

        task_issues = verify_task_result(task, res, profile)
        all_issues.extend(task_issues)
        errors = [i for i in task_issues if i.severity == "error"]
        if errors:
            failed_ids.append(task.task_id)
            repairs[task.task_id] = "; ".join(i.repair_hint or i.message for i in errors)
        else:
            verified_ids.append(task.task_id)

    retry_needed = bool(failed_ids) and retry_count < max_retries
    report = VerificationReport(
        passed=len(failed_ids) == 0,
        retry_needed=retry_needed,
        issues=all_issues,
        verified_task_ids=verified_ids,
        failed_task_ids=failed_ids,
    )
    return report, repairs


def verifier_node(state: AnalysisGraphState) -> dict[str, Any]:
    """LangGraph Verifier / Critic Node."""
    t0 = time.perf_counter()
    settings = get_settings()
    retry_count = state.get("retry_count", 0)
    report, repairs = run_verifier(
        plan=state["plan"],
        results=state["analytics_results"],
        profile=state["profile"],
        retry_count=retry_count,
        max_retries=settings.max_verifier_retries,
    )
    next_retry_count = retry_count + 1 if report.retry_needed else retry_count

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    traces = list(state.get("node_traces", []))
    traces.append(
        NodeTrace(
            node="verifier",
            status="retried" if report.retry_needed else "completed",
            latency_ms=latency_ms,
            detail=(
                f"Verified {len(report.verified_task_ids)} tasks, "
                f"{len(report.failed_task_ids)} failed"
                + (f" (scheduling retry {next_retry_count}/{settings.max_verifier_retries})" if report.retry_needed else ".")
            ),
        )
    )
    return {
        "verification": report,
        "retry_count": next_retry_count,
        "repair_instructions": repairs if report.retry_needed else {},
        "node_traces": traces,
    }
