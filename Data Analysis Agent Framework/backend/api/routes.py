"""FastAPI endpoints for dataset upload, sample discovery, and LangGraph analysis execution."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.core.config import INTERNAL_ANALYSIS_GOAL, get_settings
from backend.core.graph import run_analysis_pipeline
from backend.core.pdf_export import generate_dashboard_pdf
from backend.core.schemas import AnalyzeRequest, DashboardPayload, DatasetUploadResponse, NodeName

router = APIRouter(prefix="/api", tags=["analysis"])

_SAFE_NAME = re.compile(r"[^a-zA-Z0-9._-]+")
PIPELINE_ORDER: list[NodeName] = [
    "profiler",
    "planner",
    "analytics",
    "verifier",
    "viz_spec",
    "narrative",
]


@dataclass
class DatasetRecord:
    dataset_id: str
    dataset_name: str
    file_path: Path
    file_format: Literal["csv", "parquet"]
    size_bytes: int


@dataclass
class RunRecord:
    run_id: str
    dataset_id: str
    dataset_name: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    current_node: NodeName | None = None
    completed_nodes: list[NodeName] = field(default_factory=list)
    retry_count: int = 0
    error_message: str | None = None
    dashboard: DashboardPayload | None = None


_DATASETS: dict[str, DatasetRecord] = {}
_RUNS: dict[str, RunRecord] = {}
_LOCK = threading.Lock()


@router.get("/health")
def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "schema_version": settings.schema_version,
    }


@router.post("/datasets/upload", response_model=DatasetUploadResponse)
async def upload_dataset(file: UploadFile = File(...)) -> DatasetUploadResponse:
    settings = get_settings()
    settings.ensure_dirs()
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a filename.")

    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".csv", ".parquet", ".pq"}:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format. Upload a .csv or .parquet file.",
        )

    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds 250 MB limit.")

    dataset_id = uuid.uuid4().hex[:12]
    safe_name = _SAFE_NAME.sub("_", Path(file.filename).name)
    dest_path = settings.upload_dir / f"{dataset_id}_{safe_name}"
    dest_path.write_bytes(content)

    fmt: Literal["csv", "parquet"] = "parquet" if suffix in {".parquet", ".pq"} else "csv"
    record = DatasetRecord(
        dataset_id=dataset_id,
        dataset_name=file.filename,
        file_path=dest_path,
        file_format=fmt,
        size_bytes=len(content),
    )
    with _LOCK:
        _DATASETS[dataset_id] = record

    return DatasetUploadResponse(
        dataset_id=dataset_id,
        dataset_name=file.filename,
        file_format=fmt,
        size_bytes=len(content),
    )


def _execute_run_job(run_id: str, dataset: DatasetRecord, focus: str | None, use_llm: bool | None) -> None:
    with _LOCK:
        rec = _RUNS[run_id]
        rec.status = "running"
        rec.current_node = "profiler"

    def _on_node(node_name: NodeName, node_state: dict[str, Any]) -> None:
        with _LOCK:
            r = _RUNS[run_id]
            if node_name not in r.completed_nodes:
                r.completed_nodes.append(node_name)
            if "retry_count" in node_state:
                r.retry_count = int(node_state["retry_count"])
            idx = PIPELINE_ORDER.index(node_name)
            if node_name == "verifier" and node_state.get("verification") and node_state["verification"].retry_needed:
                r.current_node = "analytics"
            elif idx + 1 < len(PIPELINE_ORDER):
                r.current_node = PIPELINE_ORDER[idx + 1]
            else:
                r.current_node = None

    internal_directive = f"{INTERNAL_ANALYSIS_GOAL} Focus: {focus}." if focus else INTERNAL_ANALYSIS_GOAL

    try:
        dashboard = run_analysis_pipeline(
            dataset_path=str(dataset.file_path),
            dataset_name=dataset.dataset_name,
            goal=internal_directive,
            run_id=run_id,
            use_llm=use_llm,
            on_node_update=_on_node,
        )
        with _LOCK:
            r = _RUNS[run_id]
            r.dashboard = dashboard
            r.status = "completed"
            r.current_node = None
    except Exception as exc:
        with _LOCK:
            r = _RUNS[run_id]
            r.status = "failed"
            r.current_node = None
            r.error_message = str(exc)


@router.post("/analyze")
def start_analysis(
    req: AnalyzeRequest,
    background_tasks: BackgroundTasks,
    sync: bool = False,
) -> dict[str, Any]:
    """Start an analysis run (async by default for live status strip; sync=true returns DashboardPayload directly)."""
    with _LOCK:
        dataset = _DATASETS.get(req.dataset_id)
    if dataset is None or not dataset.file_path.exists():
        raise HTTPException(status_code=404, detail=f"Dataset '{req.dataset_id}' not found.")

    run_id = uuid.uuid4().hex[:12]
    run_rec = RunRecord(
        run_id=run_id,
        dataset_id=dataset.dataset_id,
        dataset_name=dataset.dataset_name,
    )
    with _LOCK:
        _RUNS[run_id] = run_rec

    if sync:
        _execute_run_job(run_id, dataset, req.focus, req.use_llm)
        with _LOCK:
            done = _RUNS[run_id]
            if done.status == "failed" or done.dashboard is None:
                raise HTTPException(status_code=500, detail=done.error_message or "Analysis failed.")
            return done.dashboard.model_dump(mode="json")

    background_tasks.add_task(_execute_run_job, run_id, dataset, req.focus, req.use_llm)
    return {
        "run_id": run_id,
        "status": "queued",
        "dataset_name": dataset.dataset_name,
    }


@router.get("/runs/{run_id}")
def get_run_status(run_id: str) -> dict[str, Any]:
    with _LOCK:
        rec = _RUNS.get(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
        return {
            "run_id": rec.run_id,
            "status": rec.status,
            "current_node": rec.current_node,
            "completed_nodes": list(rec.completed_nodes),
            "retry_count": rec.retry_count,
            "error_message": rec.error_message,
            "dashboard": rec.dashboard.model_dump(mode="json") if rec.dashboard else None,
        }


@router.get("/runs/{run_id}/events")
async def stream_run_events(run_id: str) -> StreamingResponse:
    """Server-Sent Events stream for live node progression in the frontend UI."""
    with _LOCK:
        if run_id not in _RUNS:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

    async def event_generator():
        last_payload = ""
        while True:
            with _LOCK:
                rec = _RUNS.get(run_id)
                if rec is None:
                    break
                snapshot = {
                    "run_id": rec.run_id,
                    "status": rec.status,
                    "current_node": rec.current_node,
                    "completed_nodes": list(rec.completed_nodes),
                    "retry_count": rec.retry_count,
                    "error_message": rec.error_message,
                    "dashboard": rec.dashboard.model_dump(mode="json") if rec.dashboard else None,
                }
                terminal = rec.status in {"completed", "failed"}
            serialized = json.dumps(snapshot)
            if serialized != last_payload:
                yield f"data: {serialized}\n\n"
                last_payload = serialized
            if terminal:
                break
            await asyncio.sleep(0.15)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


class PdfExportRequest(BaseModel):
    chart_images: dict[str, str] = Field(default_factory=dict)


@router.get("/runs/{run_id}/export-pdf")
def export_run_pdf_get(run_id: str) -> Response:
    """Export a completed analysis run as a PDF report (server-rendered charts)."""
    return _build_pdf_response(run_id, chart_images={})


@router.post("/runs/{run_id}/export-pdf")
def export_run_pdf_post(run_id: str, req: PdfExportRequest) -> Response:
    """Export a completed analysis run as a PDF report using client-captured Plotly PNGs."""
    return _build_pdf_response(run_id, chart_images=req.chart_images)


def _build_pdf_response(run_id: str, chart_images: dict[str, str]) -> Response:
    with _LOCK:
        rec = _RUNS.get(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
        if rec.status != "completed" or rec.dashboard is None:
            raise HTTPException(status_code=409, detail="Run has not completed yet.")
        payload = rec.dashboard

    pdf_bytes = generate_dashboard_pdf(payload, chart_images=chart_images)
    stem = _SAFE_NAME.sub("_", Path(payload.dataset_name).stem)
    filename = f"{stem}_report_{run_id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
