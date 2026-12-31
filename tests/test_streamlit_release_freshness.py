"""Seam tests for Streamlit Release loader integration and multi-page freshness UI."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from analysis import MANIFEST_FILENAME
from analysis.matchup_model import train_and_save_from_duckdb
from orchestration.release_gate import publish_release_bundle
from project_config import ROOT
from tests.dbt_helpers import build_synthetic_diagnosis_gold_duckdb

APP_MAIN = ROOT / "app" / "main.py"


@pytest.fixture(scope="module")
def verified_release_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("streamlit_release_bundle")
    duckdb_path = build_synthetic_diagnosis_gold_duckdb(work / "gold_build")
    model_path = work / "staging" / "model.joblib"
    train_and_save_from_duckdb(
        duckdb_path,
        model_path,
        prior_strength=6.0,
        random_state=42,
    )
    release_dir = work / "release"
    publish_release_bundle(
        duckdb_path,
        model_path,
        release_dir,
        release_version="v20261231-ui",
        generated_at="2026-12-31T10:30:00+00:00",
    )
    return release_dir


def _sidebar_text(at: AppTest) -> str:
    return "\n".join(
        [
            *(str(c.value) for c in at.sidebar.caption),
            *(str(m.value) for m in at.sidebar.markdown),
        ]
    )


def test_streamlit_displays_verified_release_version_freshness_and_coverage_across_pages(
    verified_release_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PTCG_DUCKDB_PATH", raising=False)
    monkeypatch.delenv("PTCG_MODEL_PATH", raising=False)
    monkeypatch.setenv("PTCG_RELEASE_DIR", str(verified_release_dir))

    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    assert not at.exception
    assert len(at.error) == 0

    for page_path in (
        None,
        "pages/matchup_matrix.py",
        "pages/archetype_deep_dive.py",
        "pages/deck_diagnosis.py",
        "pages/card_browser.py",
    ):
        if page_path is not None:
            at.switch_page(page_path).run()
        assert not at.exception
        assert len(at.error) == 0
        sidebar = _sidebar_text(at)
        assert "v20261231-ui" in sidebar
        assert "2026/12/31 10:30 UTC" in sidebar
        assert "2026/10/15 – 2026/10/20" in sidebar


def test_streamlit_surfaces_explicit_error_when_release_manifest_is_tampered(
    verified_release_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken_dir = tmp_path / "broken_release"
    broken_dir.mkdir()
    (broken_dir / MANIFEST_FILENAME).write_text(
        (verified_release_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # Missing analytics.duckdb referenced in manifest -> Fail-Closed ReleaseArtifactError
    monkeypatch.delenv("PTCG_DUCKDB_PATH", raising=False)
    monkeypatch.delenv("PTCG_MODEL_PATH", raising=False)
    monkeypatch.setenv("PTCG_RELEASE_DIR", str(broken_dir))

    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()

    assert not at.exception
    all_errors = [*(str(e.value) for e in at.error), *(str(e.value) for e in at.sidebar.error)]
    assert len(all_errors) >= 1
    assert any("missing" in msg.lower() or "驗證失敗" in msg for msg in all_errors)
