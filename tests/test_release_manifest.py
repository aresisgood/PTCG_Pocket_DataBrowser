"""Seam tests for the Release Manifest contract and bundle verification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from analysis.model_types import (
    BenchmarkMethodMetrics,
    ModelTrainingPeriod,
    TimeSplitBenchmarkReport,
)
from analysis.release_manifest import (
    MANIFEST_FILENAME,
    RELEASE_MANIFEST_VERSION,
    ArtifactFileInfo,
    ReleaseArtifactError,
    ReleaseDatasetSummary,
    ReleaseManifest,
    ReleaseModelSummary,
    describe_artifact_file,
    load_release_manifest,
    verify_release_bundle,
    write_release_manifest,
)


def _sample_benchmark() -> TimeSplitBenchmarkReport:
    return TimeSplitBenchmarkReport(
        train_start_date="2026-09-01",
        train_end_date="2026-10-15",
        test_start_date="2026-10-16",
        test_end_date="2026-10-31",
        n_train_matches=120,
        n_test_matches=40,
        n_train_tournaments=6,
        n_test_tournaments=2,
        unseen_archetype_pair_fraction=0.25,
        prior_strength=6.0,
        raw_lookup=BenchmarkMethodMetrics("raw_lookup", 0.55, 0.72, 0.26, 0.55),
        empirical_bayes=BenchmarkMethodMetrics("empirical_bayes", 0.58, 0.67, 0.24, 0.58),
        linear_baseline=BenchmarkMethodMetrics("linear_baseline", 0.57, 0.68, 0.24, 0.57),
        lightgbm=BenchmarkMethodMetrics("lightgbm", 0.64, 0.63, 0.22, 0.62),
    )


def _sample_manifest(
    duckdb_info: ArtifactFileInfo,
    model_info: ArtifactFileInfo | None = None,
) -> ReleaseManifest:
    artifacts: dict[str, ArtifactFileInfo] = {"duckdb": duckdb_info}
    model_summary: ReleaseModelSummary | None = None
    if model_info is not None:
        artifacts["model"] = model_info
        model_summary = ReleaseModelSummary(
            artifact_version=2,
            model_type="symmetric_lightgbm",
            trained_at="2026-12-31T10:00:00+00:00",
            training_period=ModelTrainingPeriod(
                start_date="2026-09-01",
                end_date="2026-10-31",
                tournaments=8,
                matches=160,
            ),
            feature_count=128,
            selected_card_count=40,
            benchmark=_sample_benchmark(),
        )
    return ReleaseManifest(
        manifest_version=RELEASE_MANIFEST_VERSION,
        release_version="v20261231-100000",
        generated_at="2026-12-31T10:05:00+00:00",
        dataset=ReleaseDatasetSummary(
            date_start="2026-09-01",
            date_end="2026-10-31",
            eligible_tournaments=8,
            total_entries=640,
            total_matches=1800,
            cards=420,
            card_prints=760,
            format_eras=("A1", "B1"),
            latest_format_era_id="B1",
        ),
        model=model_summary,
        artifacts=artifacts,
    )


def test_release_manifest_round_trip_and_bundle_verification(tmp_path: Path) -> None:
    db_file = tmp_path / "analytics.duckdb"
    db_file.write_bytes(b"synthetic-duckdb-bytes")
    model_file = tmp_path / "model.joblib"
    model_file.write_bytes(b"synthetic-model-bytes")

    manifest = _sample_manifest(
        describe_artifact_file(db_file),
        describe_artifact_file(model_file),
    )
    manifest_path = write_release_manifest(manifest, tmp_path / MANIFEST_FILENAME)

    loaded = load_release_manifest(manifest_path)
    assert loaded == manifest
    assert loaded.to_dict() == json.loads(manifest_path.read_text(encoding="utf-8"))

    verified = verify_release_bundle(tmp_path, require_model=True)
    assert verified.release_version == "v20261231-100000"
    assert verified.dataset.date_start == "2026-09-01"
    assert verified.dataset.date_end == "2026-10-31"
    assert verified.model is not None
    assert verified.model.benchmark.lightgbm.auc == pytest.approx(0.64)


def test_release_manifest_rejects_unsupported_version_and_path_traversal() -> None:
    valid_info = ArtifactFileInfo(
        filename="analytics.duckdb",
        sha256="a" * 64,
        size_bytes=128,
    )
    payload = _sample_manifest(valid_info).to_dict()

    bad_version = dict(payload, manifest_version=99)
    with pytest.raises(ReleaseArtifactError, match="unsupported release manifest version"):
        ReleaseManifest.from_dict(bad_version)

    bad_bool_version = dict(payload, manifest_version=True)
    with pytest.raises(ReleaseArtifactError, match="unsupported release manifest version"):
        ReleaseManifest.from_dict(bad_bool_version)

    traversal_payload = dict(
        payload,
        artifacts={
            "duckdb": {
                "filename": "../escape.duckdb",
                "sha256": "a" * 64,
                "size_bytes": 10,
            }
        },
    )
    with pytest.raises(ReleaseArtifactError, match="filename"):
        ReleaseManifest.from_dict(traversal_payload)


def test_verify_release_bundle_fails_closed_on_tampered_or_missing_artifact(tmp_path: Path) -> None:
    db_file = tmp_path / "analytics.duckdb"
    db_file.write_bytes(b"original-duckdb-content")
    model_file = tmp_path / "model.joblib"
    model_file.write_bytes(b"original-model-content")

    manifest = _sample_manifest(
        describe_artifact_file(db_file),
        describe_artifact_file(model_file),
    )
    write_release_manifest(manifest, tmp_path / MANIFEST_FILENAME)

    # Tampering with DuckDB bytes triggers checksum mismatch
    db_file.write_bytes(b"tampered-duckdb-content")
    with pytest.raises(ReleaseArtifactError, match="checksum"):
        verify_release_bundle(tmp_path, require_model=True)

    # Restore DuckDB and delete model -> missing file triggers error
    db_file.write_bytes(b"original-duckdb-content")
    model_file.unlink()
    with pytest.raises(ReleaseArtifactError, match="missing"):
        verify_release_bundle(tmp_path, require_model=True)


def test_release_manifest_rejects_inconsistent_model_and_date_ranges(tmp_path: Path) -> None:
    db_file = tmp_path / "analytics.duckdb"
    db_file.write_bytes(b"db-bytes")
    payload = _sample_manifest(describe_artifact_file(db_file)).to_dict()

    # Inverted coverage date range
    bad_dates = json.loads(json.dumps(payload))
    bad_dates["dataset"]["date_start"] = "2026-11-01"
    bad_dates["dataset"]["date_end"] = "2026-10-01"
    with pytest.raises(ReleaseArtifactError, match="date_start"):
        ReleaseManifest.from_dict(bad_dates)

    # Model artifact declared without model summary
    bad_model = json.loads(json.dumps(payload))
    bad_model["artifacts"]["model"] = {
        "filename": "model.joblib",
        "sha256": "b" * 64,
        "size_bytes": 16,
    }
    with pytest.raises(ReleaseArtifactError, match="model summary"):
        ReleaseManifest.from_dict(bad_model)

    # Corrupt JSON file
    corrupt_path = tmp_path / MANIFEST_FILENAME
    corrupt_path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ReleaseArtifactError, match="invalid release manifest JSON"):
        load_release_manifest(corrupt_path)
