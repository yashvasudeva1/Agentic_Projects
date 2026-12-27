# Data Analysis Agents Framework

Production-oriented **Multi-Agent Data Analysis & Interactive Dashboard Application** powered by **LangGraph**, **FastAPI**, **DuckDB/Pandas**, **Pydantic**, and **React + Vite + Tailwind CSS + Plotly**.

## Architecture

A strict, checkpointed 6-node LangGraph state machine (`backend/core/graph.py`) with typed Pydantic contracts (`backend/core/schemas.py`):

1. **Profiler (`backend/agents/profiler.py`)**: Inspects uploaded CSV/Parquet schema, semantic types, units, null percentages, cardinality, IQR outliers, and date ranges into `DataProfile`.
2. **Planner (`backend/agents/planner.py`)**: Builds an acyclic `AnalysisPlan` DAG of 3–6 KPIs and chart slices (LLM-backed when `OPENAI_API_KEY` is configured, with deterministic schema-aware fallback).
3. **Analytics (`backend/agents/analytics.py`)**: Runs DuckDB SQL and Pandas calculations in `backend/core/sandbox.py` (read-only access, AST/SQL guards, no network/file writes, timeout enforcement, row-count logging).
4. **Verifier (`backend/agents/verifier.py`)**: Validates outputs against empty slices, division-by-zero/nulls, unit mismatches, and ungrouped joins, with up to 2 capped retries back to Analytics.
5. **Viz Spec (`backend/agents/viz_spec.py`)**: Produces declarative Plotly JSON specifications (`data`, `layout`, `config`) with per-widget error isolation.
6. **Narrative (`backend/agents/narrative.py`)**: Generates a grounded executive summary, key drivers, caveats, and 3 clickable follow-up questions strictly from verified outputs, returning a versioned `DashboardPayload`.

## Running Locally

### Backend (FastAPI)
```bash
uvicorn backend.api.main:app --host 127.0.0.1 --port 8000
```

### Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```

### Tests
```bash
pytest -v tests/
```
