"""Seam tests for CI / weekly Release workflows, HF Spaces config, and Release notes rendering."""

from __future__ import annotations

from pathlib import Path

from analysis import (
    RELEASE_MANIFEST_VERSION,
    ArtifactFileInfo,
    BenchmarkMethodMetrics,
    ModelTrainingPeriod,
    ReleaseDatasetSummary,
    ReleaseManifest,
    ReleaseModelSummary,
    TimeSplitBenchmarkReport,
)
from project_config import ROOT


def _sample_manifest() -> ReleaseManifest:
    benchmark = TimeSplitBenchmarkReport(
        train_start_date="2026-09-01",
        train_end_date="2026-10-15",
        test_start_date="2026-10-16",
        test_end_date="2026-10-31",
        n_train_matches=3200,
        n_test_matches=800,
        n_train_tournaments=40,
        n_test_tournaments=10,
        unseen_archetype_pair_fraction=0.22,
        prior_strength=6.0,
        raw_lookup=BenchmarkMethodMetrics("raw_lookup", 0.561, 1.412, 0.258, 0.548),
        empirical_bayes=BenchmarkMethodMetrics("empirical_bayes", 0.584, 0.674, 0.241, 0.562),
        linear_baseline=BenchmarkMethodMetrics("linear_baseline", 0.558, 0.688, 0.248, 0.549),
        lightgbm=BenchmarkMethodMetrics("lightgbm", 0.629, 0.642, 0.225, 0.594),
    )
    return ReleaseManifest(
        manifest_version=RELEASE_MANIFEST_VERSION,
        release_version="data-v20261231",
        generated_at="2026-12-31T02:00:00+00:00",
        dataset=ReleaseDatasetSummary(
            date_start="2026-09-01",
            date_end="2026-10-31",
            eligible_tournaments=50,
            total_entries=4200,
            total_matches=18500,
            cards=2300,
            card_prints=4100,
            format_eras=("A1", "B1"),
            latest_format_era_id="B1",
        ),
        model=ReleaseModelSummary(
            artifact_version=2,
            model_type="symmetric_lightgbm",
            trained_at="2026-12-31T01:55:00+00:00",
            feature_count=128,
            selected_card_count=40,
            training_period=ModelTrainingPeriod(
                start_date="2026-09-01",
                end_date="2026-10-31",
                tournaments=50,
                matches=4000,
            ),
            benchmark=benchmark,
        ),
        artifacts={
            "duckdb": ArtifactFileInfo(
                filename="analytics.duckdb",
                sha256="a" * 64,
                size_bytes=2_400_000,
            ),
            "model": ArtifactFileInfo(
                filename="model.joblib",
                sha256="b" * 64,
                size_bytes=320_000,
            ),
        },
    )


def test_format_release_notes_includes_coverage_sha256_and_benchmark_table():
    from orchestration.release_notes import format_release_notes

    notes = format_release_notes(_sample_manifest())

    assert "data-v20261231" in notes
    assert "2026/09/01" in notes
    assert "2026/10/31" in notes
    assert "50" in notes
    assert "18,500" in notes
    assert "Empirical Bayes" in notes
    assert "LightGBM" in notes
    assert "0.629" in notes
    assert "0.642" in notes
    assert "analytics.duckdb" in notes
    assert "model.joblib" in notes


def test_ci_workflow_checks_lint_types_tests_dbt_and_streamlit_docker_smoke():
    ci_path = ROOT / ".github" / "workflows" / "tests.yml"
    content = ci_path.read_text(encoding="utf-8")

    assert "--cov=api" not in content
    assert "/api/health" not in content
    assert "--cov=orchestration" in content
    assert "--cov=app" in content
    assert "ruff check" in content
    assert "mypy" in content
    assert "orchestration.synthetic_smoke" in content
    assert "7860" in content
    assert "/_stcore/health" in content
    assert "PTCG_RELEASE_DIR" in content


def test_weekly_release_workflow_orchestrates_dagster_fail_closed_release_and_hf_sync():
    workflow_path = ROOT / ".github" / "workflows" / "weekly-release.yml"
    assert workflow_path.is_file(), "weekly-release.yml workflow is missing"
    content = workflow_path.read_text(encoding="utf-8")

    assert "schedule:" in content
    assert "workflow_dispatch:" in content
    assert "python -m orchestration" in content
    assert "verify_release_bundle" in content
    assert "gh release create" in content
    assert "analytics.duckdb" in content
    assert "model.joblib" in content
    assert "manifest.json" in content
    assert "HF_TOKEN" in content
    assert "HF_SPACE_ID" in content
    assert "deploy/huggingface/README.md" in content
    assert "git archive HEAD" in content
    assert ".dockerignore" in content


def test_huggingface_space_manifest_targets_docker_sdk_on_port_7860():
    hf_readme: Path = ROOT / "deploy" / "huggingface" / "README.md"
    assert hf_readme.is_file(), "deploy/huggingface/README.md is missing"
    content = hf_readme.read_text(encoding="utf-8")

    assert content.startswith("---\n")
    assert "sdk: docker" in content
    assert "app_port: 7860" in content
