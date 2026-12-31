"""Seam tests for synthetic Release smoke builder and Streamlit/HF Docker contract."""

from __future__ import annotations

from pathlib import Path

from analysis import AnalysisEngine, DeckCardInput, DeckDiagnosisQuery, verify_release_bundle
from project_config import ROOT


def test_dockerfile_targets_streamlit_on_hf_spaces_port_with_non_root_uid_1000():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "uvicorn" not in dockerfile
    assert "api.main" not in dockerfile
    assert "COPY api" not in dockerfile
    assert "COPY web" not in dockerfile
    assert "COPY data" not in dockerfile
    assert "libgomp1" in dockerfile
    assert "1000" in dockerfile
    assert "EXPOSE 7860" in dockerfile
    assert "/_stcore/health" in dockerfile
    assert "streamlit" in dockerfile
    assert "app/main.py" in dockerfile


def test_synthetic_smoke_builder_produces_verified_release_bundle(tmp_path: Path):
    from orchestration.synthetic_smoke import build_synthetic_release_bundle

    release_dir = tmp_path / "release"
    manifest = build_synthetic_release_bundle(
        release_dir,
        work_dir=tmp_path / "work",
        release_version="smoke-v1",
    )

    verified = verify_release_bundle(release_dir, require_model=True)
    assert verified == manifest
    assert verified.release_version == "smoke-v1"
    assert verified.dataset.eligible_tournaments >= 2
    assert verified.dataset.cards >= 4
    assert verified.lgbm_metrics is not None

    engine = AnalysisEngine.from_duckdb(
        release_dir / verified.duckdb_artifact.filename,
        model_path=(
            release_dir / verified.model_artifact.filename
            if verified.model_artifact is not None
            else None
        ),
    )
    overview = engine.meta_overview()
    assert overview.eligible_tournaments >= 2
    assert len(overview.archetypes) >= 2

    page = engine.search_cards()
    assert page.total_count >= 4

    sample_cards = [
        DeckCardInput(identifier=card.canonical_print_id, count=2)
        for card in page.items[:10]
    ]
    diagnosis = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=tuple(sample_cards), format_era_id=overview.format_era_id)
    )
    assert diagnosis.ml_available is True
    assert diagnosis.ml_win_rate is not None
