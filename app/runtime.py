"""Runtime artifact wiring for the Streamlit application."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from analysis import AnalysisEngine
from project_config import GOLD_DUCKDB

DUCKDB_ENV_VAR = "PTCG_DUCKDB_PATH"


def resolve_duckdb_path() -> Path:
    """Resolve the active Gold DuckDB path from environment or repository default."""
    raw = os.environ.get(DUCKDB_ENV_VAR, "").strip()
    return Path(raw) if raw else GOLD_DUCKDB


@st.cache_resource
def _cached_engine(duckdb_path: str) -> AnalysisEngine:
    return AnalysisEngine.from_duckdb(duckdb_path)


def load_engine() -> AnalysisEngine:
    """Load a cached AnalysisEngine backed by the configured Gold DuckDB artifact."""
    return _cached_engine(str(resolve_duckdb_path()))
