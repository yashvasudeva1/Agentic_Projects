"""Unit and API tests for PDF report export with visualizations and insights."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.graph import run_analysis_pipeline
from backend.core.pdf_export import generate_dashboard_pdf


@pytest.fixture
def sample_csv(tmp_path: Path) -> Path:
    df = pd.DataFrame(
        {
            "date": pd.date_range("2023-01-01", periods=90, freq="D").astype(str),
            "temp (°C)": [15.0 + (i % 25) for i in range(90)],
            "humidity (%)": [40.0 + (i % 35) for i in range(90)],
            "rain (mm)": [0.0 if i % 5 else 8.2 for i in range(90)],
        }
    )
    path = tmp_path / "pdf_test.csv"
    df.to_csv(path, index=False)
    return path


def test_generate_dashboard_pdf_with_server_rendered_charts(sample_csv: Path):
    payload = run_analysis_pipeline(
        dataset_path=str(sample_csv),
        dataset_name=sample_csv.name,
        use_llm=False,
    )
    pdf_bytes = generate_dashboard_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 15_000


def test_fastapi_pdf_export_endpoints(sample_csv: Path):
    app = create_app()
    client = TestClient(app)

    with sample_csv.open("rb") as f:
        up = client.post("/api/datasets/upload", files={"file": ("pdf_test.csv", f, "text/csv")})
    assert up.status_code == 200
    dataset_id = up.json()["dataset_id"]

    run_res = client.post("/api/analyze?sync=true", json={"dataset_id": dataset_id, "use_llm": False})
    assert run_res.status_code == 200
    run_id = run_res.json()["run_id"]

    get_pdf = client.get(f"/api/runs/{run_id}/export-pdf")
    assert get_pdf.status_code == 200
    assert get_pdf.headers["content-type"] == "application/pdf"
    assert get_pdf.content.startswith(b"%PDF-")
    assert f"pdf_test_report_{run_id}.pdf" in get_pdf.headers["content-disposition"]

    post_pdf = client.post(f"/api/runs/{run_id}/export-pdf", json={"chart_images": {}})
    assert post_pdf.status_code == 200
    assert post_pdf.content.startswith(b"%PDF-")
