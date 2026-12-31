"""Seam tests for the contracted public package facade and legacy removal."""

from __future__ import annotations

import importlib.util
import subprocess
import sys

from project_config import ROOT


def test_importing_analysis_does_not_eagerly_import_ml_libraries():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import analysis, sys; "
                "assert 'sklearn' not in sys.modules; "
                "assert 'lightgbm' not in sys.modules; "
                "assert 'shap' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


def test_offline_matchup_model_apis_remain_public_lazy_exports():
    from analysis import (
        ModelArtifactError,
        SymmetricLightGBMModel,
        evaluate_time_split_benchmark,
        time_based_split,
        train_and_save_from_duckdb,
    )

    assert callable(train_and_save_from_duckdb)
    assert callable(evaluate_time_split_benchmark)
    assert callable(time_based_split)
    assert SymmetricLightGBMModel is not None
    assert issubclass(ModelArtifactError, RuntimeError)


def test_legacy_api_web_and_snapshot_modules_are_retired():
    import analysis

    for legacy_dir in ("api", "web"):
        assert not (ROOT / legacy_dir).exists(), f"legacy directory still exists: {legacy_dir}"

    for legacy_module in (
        "api",
        "analysis.artifacts",
        "analysis.build",
        "analysis.classify",
        "analysis.features",
        "analysis.matchups",
        "analysis.model",
        "analysis.predict",
        "analysis.train_ml",
    ):
        assert importlib.util.find_spec(legacy_module) is None, (
            f"legacy module should be removed: {legacy_module}"
        )

    for legacy_symbol in (
        "AnalysisSnapshot",
        "ArchetypeIdentity",
        "MatchupSummary",
        "MetaArchetype",
        "MetaSnapshot",
        "Prediction",
        "build_analysis",
        "train_model",
    ):
        assert not hasattr(analysis, legacy_symbol), (
            f"legacy export should be removed from analysis: {legacy_symbol}"
        )
