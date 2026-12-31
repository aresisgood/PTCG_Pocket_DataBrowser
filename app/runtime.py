"""Runtime artifact wiring for the Streamlit application."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from analysis import AnalysisEngine
from project_config import GOLD_DUCKDB, GOLD_MODEL_PATH

DUCKDB_ENV_VAR = "PTCG_DUCKDB_PATH"
MODEL_ENV_VAR = "PTCG_MODEL_PATH"


def resolve_duckdb_path() -> Path:
    """Resolve the active Gold DuckDB path from environment or repository default."""
    raw = os.environ.get(DUCKDB_ENV_VAR, "").strip()
    return Path(raw) if raw else GOLD_DUCKDB


def resolve_model_path(duckdb_path: Path | None = None) -> Path:
    """Resolve the optional versioned ML model path from env or beside the active Gold DuckDB."""
    raw_model = os.environ.get(MODEL_ENV_VAR, "").strip()
    if raw_model:
        return Path(raw_model)
    raw_duckdb = os.environ.get(DUCKDB_ENV_VAR, "").strip()
    if raw_duckdb:
        resolved_db = duckdb_path or Path(raw_duckdb)
        return resolved_db.parent / "model.joblib"
    return GOLD_MODEL_PATH


@st.cache_resource
def _cached_engine(duckdb_path: str, model_path: str | None) -> AnalysisEngine:
    return AnalysisEngine.from_duckdb(duckdb_path, model_path=model_path)


def load_engine(*, include_model: bool = False) -> AnalysisEngine:
    """Load a cached AnalysisEngine backed by Gold DuckDB and optionally the ML model."""
    duckdb_path = resolve_duckdb_path()
    model_path = str(resolve_model_path(duckdb_path)) if include_model else None
    return _cached_engine(str(duckdb_path), model_path)
