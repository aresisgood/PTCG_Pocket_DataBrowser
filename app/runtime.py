"""Runtime artifact wiring, Release freshness sidebar, and cached AnalysisEngine loader."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from analysis import AnalysisEngine, ReleaseArtifactError, ReleaseManifest
from app.release_loader import (
    DUCKDB_ENV_VAR,
    MODEL_ENV_VAR,
    RELEASE_CACHE_DIR_ENV_VAR,
    RELEASE_DIR_ENV_VAR,
    RELEASE_REPO_ENV_VAR,
    RELEASE_TAG_ENV_VAR,
    ResolvedRelease,
    resolve_release_artifacts,
)
from project_config import GOLD_MODEL_PATH

_SOURCE_LABELS: dict[str, str] = {
    "github_release": "GitHub Release（已驗證快取）",
    "local_release": "本機 Release 目錄（已驗證）",
    "local_override": "本機開發路徑覆寫",
    "local_default": "專案預設路徑",
}


def _env_cache_key() -> tuple[str, str, str, str, str, str]:
    return (
        os.environ.get(DUCKDB_ENV_VAR, "").strip(),
        os.environ.get(MODEL_ENV_VAR, "").strip(),
        os.environ.get(RELEASE_DIR_ENV_VAR, "").strip(),
        os.environ.get(RELEASE_REPO_ENV_VAR, "").strip(),
        os.environ.get(RELEASE_TAG_ENV_VAR, "").strip(),
        os.environ.get(RELEASE_CACHE_DIR_ENV_VAR, "").strip(),
    )


def resolve_duckdb_path() -> Path:
    """Resolve the active Gold DuckDB path (Fail-Closed on invalid Release manifests)."""
    return load_release_info().duckdb_path


def resolve_model_path(duckdb_path: Path | None = None) -> Path:
    """Resolve the optional versioned ML model path (Fail-Closed on invalid Release manifests)."""
    resolved = load_release_info()
    if resolved.model_path is not None:
        return resolved.model_path
    resolved_db = duckdb_path or resolved.duckdb_path
    return resolved_db.parent / "model.joblib" if resolved_db else GOLD_MODEL_PATH


@st.cache_resource
def _cached_resolved_release(
    env_key: tuple[str, str, str, str, str, str],
) -> ResolvedRelease:
    del env_key  # Included strictly to invalidate cache when environment overrides change.
    return resolve_release_artifacts()


def load_release_info() -> ResolvedRelease:
    """Resolve and cache active Release metadata and verified local artifact paths."""
    return _cached_resolved_release(_env_cache_key())


@st.cache_resource
def _cached_engine(duckdb_path: str, model_path: str | None) -> AnalysisEngine:
    return AnalysisEngine.from_duckdb(duckdb_path, model_path=model_path)


def load_engine(*, include_model: bool = False) -> AnalysisEngine:
    """Load a cached AnalysisEngine backed by verified Gold DuckDB and optional ML model."""
    resolved = load_release_info()
    model_path = (
        str(resolved.model_path)
        if include_model and resolved.model_path is not None
        else None
    )
    return _cached_engine(str(resolved.duckdb_path), model_path)


def format_timestamp_tw(iso_timestamp: str) -> str:
    """Format an ISO-8601 timestamp into Taiwan YYYY/MM/DD HH:MM UTC display text."""
    dt = datetime.fromisoformat(iso_timestamp)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
        return dt.strftime("%Y/%m/%d %H:%M UTC")
    return dt.strftime("%Y/%m/%d %H:%M")


def format_date_span_tw(manifest: ReleaseManifest) -> str:
    """Format inclusive Eligible Tournament coverage range as YYYY/MM/DD – YYYY/MM/DD."""
    start = manifest.dataset.date_start
    end = manifest.dataset.date_end
    if not start or not end:
        return "尚無合格賽事"
    return f"{start.replace('-', '/')} – {end.replace('-', '/')}"


def render_release_status_sidebar() -> None:
    """Render current data version, freshness timestamp, and coverage span in the sidebar."""
    with st.sidebar:
        st.divider()
        st.markdown("**資料版本與新鮮度**")
        try:
            resolved = load_release_info()
        except ReleaseArtifactError as exc:
            st.error(f"Release 產物驗證失敗：{exc}")
            return

        source_label = _SOURCE_LABELS.get(resolved.source, resolved.source)
        manifest = resolved.manifest
        if manifest is not None:
            st.caption(f"資料版本：`{manifest.release_version}`")
            st.caption(f"更新時間：{format_timestamp_tw(manifest.generated_at)}")
            st.caption(f"涵蓋賽事區間：{format_date_span_tw(manifest)}")
            st.caption(
                f"資料量：{manifest.dataset.eligible_tournaments:,} 場賽事 · "
                f"{manifest.dataset.total_matches:,} 場對局 · "
                f"{manifest.dataset.cards:,} 張 Card"
            )
            if manifest.lgbm_metrics is not None:
                lgbm = manifest.lgbm_metrics
                auc_txt = f"{lgbm.auc:.3f}" if lgbm.auc is not None else "—"
                st.caption(
                    f"模型評估：AUC {auc_txt} · Log-loss {lgbm.log_loss:.3f}"
                )
            st.caption(f"載入來源：{source_label}")
            return

        st.caption("資料版本：本機開發資料（無 manifest.json）")
        if resolved.duckdb_path.is_file():
            updated = datetime.fromtimestamp(
                resolved.duckdb_path.stat().st_mtime, tz=UTC
            ).strftime("%Y/%m/%d %H:%M UTC")
            st.caption(f"檔案更新時間：{updated}")
        st.caption(f"載入來源：{source_label}")
