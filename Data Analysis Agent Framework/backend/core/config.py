"""Application settings for Data Analysis Agents Framework."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Internal directive never exposed or editable in the UI
INTERNAL_ANALYSIS_GOAL = (
    "Perform comprehensive exploratory, statistical, temporal, correlation, anomaly, "
    "and segmentation analysis with interactive visualizations."
)


class Settings(BaseModel):
    app_name: str = "Data Analysis Agents Framework"
    schema_version: str = "1.1.0"
    project_root: Path = PROJECT_ROOT
    upload_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "uploads")
    max_upload_bytes: int = 250 * 1024 * 1024  # 250 MB
    polars_row_threshold: int = 2_000
    polars_bytes_threshold: int = 2 * 1024 * 1024  # 2 MB
    sandbox_timeout_seconds: float = 8.0
    sandbox_max_rows: int = 5000
    max_verifier_retries: int = 2
    llm_model: str = Field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    use_llm: bool = Field(
        default_factory=lambda: os.getenv("USE_LLM", "true").lower() in {"1", "true", "yes"}
        and bool(os.getenv("OPENAI_API_KEY"))
    )

    def ensure_dirs(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
