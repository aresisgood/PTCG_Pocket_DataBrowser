"""Dagster Definitions entrypoint and programmatic pipeline runner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dagster import AssetsDefinition, Definitions, define_asset_job, materialize
from dagster_dbt import DbtCliResource

from analysis.release_manifest import MANIFEST_FILENAME
from project_config import DBT_PROJECT_DIR
from scraper.card_catalog import CardSource
from scraper.tournament_dataset import TournamentSource

from .assets import (
    build_dbt_analytics_assets,
    matchup_lgbm_model,
    raw_card_catalog,
    raw_tournament_bronze,
    release_bundle,
    validated_bronze_cards,
    validated_bronze_tournaments,
)
from .dbt_project import ensure_dbt_manifest, resolve_dbt_executable
from .resources import (
    CardIngestionConfigResource,
    CardSourceProvider,
    ModelTrainingConfigResource,
    PipelinePathsResource,
    TournamentIngestionConfigResource,
    TournamentSourceProvider,
)


@dataclass(frozen=True, slots=True)
class PipelineRunResult:
    """Outcome summary returned by materialize_release_pipeline."""

    success: bool
    manifest_path: Path | None
    failed_steps: tuple[str, ...]
    error_messages: tuple[str, ...]


def _assemble_pipeline_components(
    *,
    paths: PipelinePathsResource | None = None,
    card_config: CardIngestionConfigResource | None = None,
    tournament_config: TournamentIngestionConfigResource | None = None,
    model_config: ModelTrainingConfigResource | None = None,
    card_source: CardSource | None = None,
    tournament_source: TournamentSource | None = None,
    dbt_manifest_path: Path | None = None,
) -> tuple[list[AssetsDefinition], dict[str, Any], PipelinePathsResource]:
    effective_paths = paths or PipelinePathsResource()
    effective_card_config = card_config or CardIngestionConfigResource()
    effective_tournament_config = tournament_config or TournamentIngestionConfigResource()
    effective_model_config = model_config or ModelTrainingConfigResource()

    project_dir = effective_paths.dbt_project_path
    manifest_target = (
        Path(effective_paths.dbt_target_dir) if effective_paths.dbt_target_dir else None
    )
    manifest_path = dbt_manifest_path or ensure_dbt_manifest(
        project_dir,
        target_dir=manifest_target,
    )
    dbt_assets_def = build_dbt_analytics_assets(manifest_path)

    assets: list[AssetsDefinition] = [
        raw_card_catalog,
        validated_bronze_cards,
        raw_tournament_bronze,
        validated_bronze_tournaments,
        dbt_assets_def,
        matchup_lgbm_model,
        release_bundle,
    ]
    resources: dict[str, Any] = {
        "paths": effective_paths,
        "card_config": effective_card_config,
        "tournament_config": effective_tournament_config,
        "model_config": effective_model_config,
        "card_source": CardSourceProvider(card_source),
        "tournament_source": TournamentSourceProvider(tournament_source),
        "dbt": DbtCliResource(
            project_dir=str(project_dir),
            profiles_dir=str(project_dir),
            dbt_executable=resolve_dbt_executable(),
        ),
    }
    return assets, resources, effective_paths


def build_definitions(
    *,
    paths: PipelinePathsResource | None = None,
    card_config: CardIngestionConfigResource | None = None,
    tournament_config: TournamentIngestionConfigResource | None = None,
    model_config: ModelTrainingConfigResource | None = None,
    card_source: CardSource | None = None,
    tournament_source: TournamentSource | None = None,
    dbt_manifest_path: Path | None = None,
) -> Definitions:
    """Assemble the complete Dagster Definitions with optional test overrides."""
    assets, resources, _ = _assemble_pipeline_components(
        paths=paths,
        card_config=card_config,
        tournament_config=tournament_config,
        model_config=model_config,
        card_source=card_source,
        tournament_source=tournament_source,
        dbt_manifest_path=dbt_manifest_path,
    )
    full_release_job = define_asset_job(
        name="weekly_meta_release_job",
        description=(
            "End-to-end Fail-Closed pipeline: Bronze ingestion -> Pandera gate -> "
            "dbt build (models + tests) -> symmetric LightGBM -> verified Release bundle."
        ),
    )
    return Definitions(
        assets=assets,
        jobs=[full_release_job],
        resources=resources,
    )


def materialize_release_pipeline(
    *,
    paths: PipelinePathsResource | None = None,
    card_config: CardIngestionConfigResource | None = None,
    tournament_config: TournamentIngestionConfigResource | None = None,
    model_config: ModelTrainingConfigResource | None = None,
    card_source: CardSource | None = None,
    tournament_source: TournamentSource | None = None,
    dbt_manifest_path: Path | None = None,
) -> PipelineRunResult:
    """Execute the full Fail-Closed Dagster asset graph in-process and report its outcome."""
    assets, resources, effective_paths = _assemble_pipeline_components(
        paths=paths,
        card_config=card_config,
        tournament_config=tournament_config,
        model_config=model_config,
        card_source=card_source,
        tournament_source=tournament_source,
        dbt_manifest_path=dbt_manifest_path,
    )
    result = materialize(
        assets=assets,
        resources=resources,
        raise_on_error=False,
    )

    failed_steps: list[str] = []
    error_messages: list[str] = []
    for event in result.all_events:
        if event.is_step_failure:
            if event.step_key:
                failed_steps.append(event.step_key)
            failure_data = event.step_failure_data
            if failure_data and failure_data.error and failure_data.error.message:
                error_messages.append(failure_data.error.message)

    manifest_file = effective_paths.release_path / MANIFEST_FILENAME
    return PipelineRunResult(
        success=result.success,
        manifest_path=manifest_file if result.success and manifest_file.is_file() else None,
        failed_steps=tuple(failed_steps),
        error_messages=tuple(error_messages),
    )


defs = build_definitions(paths=PipelinePathsResource(dbt_project_dir=str(DBT_PROJECT_DIR)))
