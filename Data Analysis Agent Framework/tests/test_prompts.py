"""The prompts promise the model things about the sandbox and the charts; check those promises offline."""

from __future__ import annotations

from pathlib import Path

import langchain_openai
import numpy as np
import pandas as pd
import polars as pl
import pytest

from backend.agents import narrative, planner
from backend.core.graph import run_analysis_pipeline
from backend.core.sandbox import execute_duckdb_sql, execute_polars_snippet


@pytest.mark.parametrize("name", planner.PLANNER_RECIPES)
def test_every_recipe_in_the_planner_prompt_runs(name: str):
    df = pl.DataFrame({
        "x": np.arange(100.0), "y": np.arange(100.0) ** 2, "g": list("ab") * 50,
        "t": pd.date_range("2024-01-01", periods=100),
    })
    code = planner.PLANNER_RECIPES[name]
    assert code in planner.PLANNER_SYSTEM_PROMPT
    run = execute_polars_snippet if name.endswith("(polars)") else execute_duckdb_sql
    assert run(df, code).row_count > 0


def test_llm_path_sends_statistics_to_both_prompts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sent: list[list[dict]] = []

    class _Model:
        def __init__(self, **_):
            pass

        def with_structured_output(self, _schema):
            return self

        def invoke(self, messages):
            sent.append(messages)
            return None  # fall back to the deterministic result

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", _Model)
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-a-real-key")
    path = tmp_path / "s.csv"
    pd.DataFrame({"v": range(100), "g": list("ab") * 50}).to_csv(path, index=False)

    run_analysis_pipeline(str(path), path.name, goal="Focus: tails", use_llm=True)

    (plan_system, plan_user), (story_system, story_user) = sent
    assert plan_system["content"] == planner.PLANNER_SYSTEM_PROMPT
    assert story_system["content"] == narrative.NARRATIVE_SYSTEM_PROMPT
    for message in (plan_user, story_user):
        assert "Focus: tails" in message["content"] and "median" in message["content"]
