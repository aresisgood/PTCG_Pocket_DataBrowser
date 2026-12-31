"""Dagster asset definitions spanning Bronze ingestion, Pandera gates, dbt, ML, and Release."""

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dagster import (
    AssetExecutionContext,
    AssetKey,
    AssetOut,
    AssetsDefinition,
    MetadataValue,
    Output,
    ResourceParam,
    asset,
    multi_asset,
)
from dagster_dbt import DbtCliResource, dbt_assets

from analysis.matchup_model import train_and_save_from_duckdb
from analysis.release_manifest import MANIFEST_FILENAME
from scraper.bronze_tournaments import collect_tournament_bronze
from scraper.card_catalog import collect_card_catalog

from .dbt_project import PtcgDbtTranslator
from .release_gate import (
    REQUIRED_GOLD_TABLES,
    ReleaseGateError,
    publish_release_bundle,
    validate_bronze_cards_parquet,
    validate_bronze_tournaments_parquet,
    validate_ml_model_artifact,
)
from .resources import (
    CardIngestionConfigResource,
    CardSourceProvider,
    ModelTrainingConfigResource,
    PipelinePathsResource,
    TournamentIngestionConfigResource,
    TournamentSourceProvider,
)

GOLD_ASSET_KEYS: tuple[AssetKey, ...] = tuple(AssetKey([table]) for table in REQUIRED_GOLD_TABLES)


@contextmanager
def _temporary_env(overrides: dict[str, str]) -> Iterator[None]:
    previous: dict[str, str | None] = {key: os.environ.get(key) for key in overrides}
    os.environ.update(overrides)
    try:
        yield
    finally:
        for key, old_value in previous.items():
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value


@asset(
    group_name="bronze_ingestion",
    description=(
        "Incrementally collect Limitless Card Print catalog with per-set shrink guard "
        "and atomic Bronze Parquet output."
    ),
)
def raw_card_catalog(
    context: AssetExecutionContext,
    paths: PipelinePathsResource,
    card_config: CardIngestionConfigResource,
    card_source: ResourceParam[CardSourceProvider],
) -> Output[str]:
    with card_source.open() as source:
        result = collect_card_catalog(
            card_config.to_options(),
            source,
            paths.data_path,
            log=context.log.info,
        )
    if card_config.fail_on_failures and result.failures:
        failed = ", ".join(failure.item_id for failure in result.failures[:10])
        raise ReleaseGateError(
            f"Fail-Closed card ingestion aborted with {len(result.failures)} failure(s): {failed}"
        )
    source_parquet = result.artifacts["bronze_cards"]
    target_parquet = paths.bronze_cards_parquet_path
    if source_parquet.resolve() != target_parquet.resolve():
        target_parquet.parent.mkdir(parents=True, exist_ok=True)
        tmp_parquet = target_parquet.with_name(f"{target_parquet.name}.tmp")
        try:
            shutil.copy2(source_parquet, tmp_parquet)
            os.replace(tmp_parquet, target_parquet)
        except BaseException:
            tmp_parquet.unlink(missing_ok=True)
            raise
    return Output(
        value=str(target_parquet),
        metadata={
            "collected_count": result.collected_count,
            "skipped_count": result.skipped_count,
            "total_cards": len(result.summary.cards),
            "failure_count": len(result.failures),
            "bronze_cards_parquet": MetadataValue.path(str(target_parquet)),
        },
    )


@asset(
    key=AssetKey(["bronze", "cards"]),
    deps=[raw_card_catalog],
    group_name="bronze_quality_gate",
    description="Pandera quality gate validating persisted Bronze Card Print Parquet.",
)
def validated_bronze_cards(
    paths: PipelinePathsResource,
) -> Output[int]:
    row_count = validate_bronze_cards_parquet(paths.bronze_cards_parquet_path)
    return Output(
        value=row_count,
        metadata={
            "row_count": row_count,
            "parquet_path": MetadataValue.path(str(paths.bronze_cards_parquet_path)),
        },
    )


@asset(
    group_name="bronze_ingestion",
    description=(
        "Incrementally ingest Limitless POCKET Tournaments, Entries, Submitted Decklists, "
        "and Matches into Hive-partitioned Bronze Parquet."
    ),
)
def raw_tournament_bronze(
    context: AssetExecutionContext,
    paths: PipelinePathsResource,
    tournament_config: TournamentIngestionConfigResource,
    tournament_source: ResourceParam[TournamentSourceProvider],
) -> Output[str]:
    with tournament_source.open() as source:
        result = collect_tournament_bronze(
            tournament_config.to_options(),
            source,
            paths.bronze_path,
            log=context.log.info,
        )
    if tournament_config.fail_on_failures and result.failures:
        failed = ", ".join(failure.item_id for failure in result.failures[:10])
        raise ReleaseGateError(
            f"Fail-Closed tournament ingestion aborted with {len(result.failures)} failure(s): "
            f"{failed}"
        )
    return Output(
        value=str(paths.bronze_path),
        metadata={
            "selected_tournaments": result.summary.selected_tournaments,
            "ingested_tournaments": len(result.summary.ingested_tournament_ids),
            "skipped_existing": len(result.summary.skipped_existing_tournament_ids),
            "written_partitions": result.summary.written_partitions,
            "bronze_dir": MetadataValue.path(str(paths.bronze_path)),
        },
    )


@multi_asset(
    deps=[raw_tournament_bronze],
    outs={
        "tournaments": AssetOut(
            key=AssetKey(["bronze", "tournaments"]),
            group_name="bronze_quality_gate",
            description="Pandera-validated Bronze Tournament partitions.",
        ),
        "entries": AssetOut(
            key=AssetKey(["bronze", "entries"]),
            group_name="bronze_quality_gate",
            description="Pandera-validated Bronze Tournament Entry partitions.",
        ),
        "entry_cards": AssetOut(
            key=AssetKey(["bronze", "entry_cards"]),
            group_name="bronze_quality_gate",
            description="Pandera-validated Bronze Submitted Decklist card partitions.",
        ),
        "matches": AssetOut(
            key=AssetKey(["bronze", "matches"]),
            group_name="bronze_quality_gate",
            description="Pandera-validated Bronze Match partitions.",
        ),
    },
    name="validated_bronze_tournaments",
)
def validated_bronze_tournaments(
    paths: PipelinePathsResource,
) -> tuple[Output[int], Output[int], Output[int], Output[int]]:
    counts = validate_bronze_tournaments_parquet(paths.bronze_path)
    return (
        Output(counts["tournaments"], metadata={"row_count": counts["tournaments"]}),
        Output(counts["entries"], metadata={"row_count": counts["entries"]}),
        Output(counts["entry_cards"], metadata={"row_count": counts["entry_cards"]}),
        Output(counts["matches"], metadata={"row_count": counts["matches"]}),
    )


def build_dbt_analytics_assets(manifest_path: Path) -> AssetsDefinition:
    """Create the dagster-dbt AssetsDefinition executing dbt build (models + all dbt tests)."""

    @dbt_assets(
        manifest=manifest_path,
        dagster_dbt_translator=PtcgDbtTranslator(),
        name="ptcg_dbt_analytics",
    )
    def _ptcg_dbt_analytics(
        context: AssetExecutionContext,
        dbt: DbtCliResource,
        paths: PipelinePathsResource,
    ) -> Iterator[Any]:
        # Rebuild a clean staging DuckDB on full runs; preserve upstream tables on subset runs.
        staging_db = paths.staging_duckdb_path
        staging_db.parent.mkdir(parents=True, exist_ok=True)
        if not context.is_subset:
            for stale in (staging_db, staging_db.with_suffix(staging_db.suffix + ".wal")):
                stale.unlink(missing_ok=True)

        target_path = Path(paths.dbt_target_dir) if paths.dbt_target_dir else None
        with _temporary_env(paths.dbt_env_vars()):
            invocation = dbt.cli(
                ["build"],
                context=context,
                target_path=target_path,
            )
            yield from invocation.stream()

    return _ptcg_dbt_analytics


@asset(
    deps=[
        AssetKey(["dim_card"]),
        AssetKey(["fct_entries"]),
        AssetKey(["fct_entry_cards"]),
        AssetKey(["fct_matches"]),
    ],
    group_name="ml_training",
    description=(
        "Train and Time-based Split benchmark the symmetric LightGBM matchup model "
        "into staging model.joblib."
    ),
)
def matchup_lgbm_model(
    paths: PipelinePathsResource,
    model_config: ModelTrainingConfigResource,
) -> Output[str]:
    staging_model = paths.staging_model_path
    staging_model.parent.mkdir(parents=True, exist_ok=True)
    staging_model.unlink(missing_ok=True)

    model, report = train_and_save_from_duckdb(
        paths.staging_duckdb_path,
        staging_model,
        format_era_id=model_config.format_era_id,
        test_fraction=model_config.test_fraction,
        split_date=model_config.split_date,
        prior_strength=model_config.prior_strength,
        max_pokemon_cards=model_config.max_pokemon_cards,
        max_trainer_cards=model_config.max_trainer_cards,
        min_card_entries=model_config.min_card_entries,
        random_state=model_config.random_state,
    )
    validated = validate_ml_model_artifact(staging_model)
    return Output(
        value=str(staging_model),
        metadata={
            "artifact_version": validated.artifact_version,
            "feature_count": validated.feature_count,
            "selected_card_count": validated.selected_card_count,
            "n_train_matches": report.n_train_matches,
            "n_test_matches": report.n_test_matches,
            "lgbm_auc": report.lightgbm.auc if report.lightgbm.auc is not None else -1.0,
            "lgbm_log_loss": report.lightgbm.log_loss,
            "lgbm_brier_score": report.lightgbm.brier_score,
            "lgbm_accuracy": report.lightgbm.accuracy,
            "model_path": MetadataValue.path(str(staging_model)),
            "trained_at": model.metadata.trained_at,
        },
    )


@asset(
    deps=[*GOLD_ASSET_KEYS, matchup_lgbm_model],
    group_name="release_gate",
    description=(
        "Fail-Closed Release Gate: publish analytics.duckdb, model.joblib, and verified "
        "manifest.json only when all upstream ingestion, Pandera, dbt, and ML checks succeed."
    ),
)
def release_bundle(
    paths: PipelinePathsResource,
) -> Output[str]:
    manifest = publish_release_bundle(
        paths.staging_duckdb_path,
        paths.staging_model_path,
        paths.release_path,
        release_version=paths.release_version,
    )
    manifest_path = paths.release_path / MANIFEST_FILENAME
    lgbm_metrics = manifest.lgbm_metrics
    return Output(
        value=str(manifest_path),
        metadata={
            "release_version": manifest.release_version,
            "generated_at": manifest.generated_at,
            "date_start": manifest.dataset.date_start or "",
            "date_end": manifest.dataset.date_end or "",
            "eligible_tournaments": manifest.dataset.eligible_tournaments,
            "total_entries": manifest.dataset.total_entries,
            "total_matches": manifest.dataset.total_matches,
            "cards": manifest.dataset.cards,
            "card_prints": manifest.dataset.card_prints,
            "lgbm_log_loss": lgbm_metrics.log_loss if lgbm_metrics else -1.0,
            "manifest_path": MetadataValue.path(str(manifest_path)),
        },
    )
