"""Fail-Closed Bronze Pandera validation, Gold DuckDB checks, and Release bundler."""

from __future__ import annotations

import math
import os
import shutil
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow.parquet as pq

from analysis.card_catalog import validate_gold_card_tables
from analysis.matchup_model import SymmetricLightGBMModel
from analysis.model_types import ModelArtifactError
from analysis.release_manifest import (
    DEFAULT_DUCKDB_FILENAME,
    DEFAULT_MODEL_FILENAME,
    MANIFEST_FILENAME,
    RELEASE_MANIFEST_VERSION,
    ReleaseArtifactError,
    ReleaseDatasetSummary,
    ReleaseManifest,
    ReleaseModelSummary,
    describe_artifact_file,
    verify_release_bundle,
    write_release_manifest,
)
from scraper.bronze_cards import BRONZE_CARD_PRINT_SCHEMA, BronzeCardValidationError
from scraper.bronze_tournaments import (
    BRONZE_TABLE_NAMES,
    PARTITION_FILENAME,
    BronzeTournamentValidationError,
    validate_bronze_table,
)

TEMPORARY_SUFFIX = ".tmp"

REQUIRED_GOLD_TABLES: tuple[str, ...] = (
    "dim_format_era",
    "dim_card",
    "dim_card_print",
    "dim_tournament",
    "fct_entries",
    "fct_entry_cards",
    "fct_matches",
    "mart_meta_summary",
    "mart_matchups",
    "mart_archetype_consensus",
    "mart_card_lift",
)


class ReleaseGateError(RuntimeError):
    """Raised when the Fail-Closed Release Gate blocks publication."""


def _iso_date_or_none(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


def validate_bronze_cards_parquet(path: Path) -> int:
    """Re-read Bronze Card Print Parquet and strictly enforce the Pandera schema."""
    if not path.is_file():
        raise BronzeCardValidationError(f"Bronze cards Parquet not found: {path}")
    frame = pq.read_table(path).to_pandas()
    for col in ("hp", "set_card_count"):
        if col in frame.columns:
            frame[col] = pd.Series(frame[col], dtype="Int64")
    if "retreat_cost" in frame.columns:
        frame["retreat_cost"] = pd.Series(frame["retreat_cost"], dtype="int64")
    try:
        validated = BRONZE_CARD_PRINT_SCHEMA.validate(frame, lazy=True)
    except Exception as exc:
        raise BronzeCardValidationError(
            f"Bronze cards Parquet Pandera validation failed: {exc}"
        ) from exc
    return len(validated)


def validate_bronze_tournaments_parquet(bronze_dir: Path) -> dict[str, int]:
    """Read every Hive partition of all four Bronze tournament tables and Pandera-validate them."""
    row_counts: dict[str, int] = {}
    for table_name in BRONZE_TABLE_NAMES:
        table_dir = bronze_dir / table_name
        parquet_files = sorted(table_dir.glob(f"year_month=*/{PARTITION_FILENAME}"))
        if not parquet_files:
            raise BronzeTournamentValidationError(
                f"Bronze {table_name} has no Parquet partitions under {table_dir}"
            )
        frames = [pq.read_table(parquet_file).to_pandas() for parquet_file in parquet_files]
        combined = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
        # Align nullable integer columns to Pandera expected dtypes before strict validation
        nullable_int_cols = (
            "organizer_id",
            "placing",
            "drop_round",
            "round",
            "phase_code",
            "table_number",
        )
        for int_col in nullable_int_cols:
            if int_col in combined.columns:
                combined[int_col] = pd.Series(combined[int_col], dtype="Int64")
        validated = validate_bronze_table(table_name, combined)
        row_counts[table_name] = len(validated)
    return row_counts


def extract_gold_dataset_summary(duckdb_path: Path) -> ReleaseDatasetSummary:
    """Verify all Gold tables exist and extract authoritative coverage & volume stats."""
    if not duckdb_path.is_file():
        raise ReleaseGateError(f"staging Gold DuckDB not found: {duckdb_path}")
    try:
        validate_gold_card_tables(duckdb_path)
    except (OSError, ValueError, duckdb.Error) as exc:
        raise ReleaseGateError(f"staging Gold DuckDB card table validation failed: {exc}") from exc

    try:
        with duckdb.connect(str(duckdb_path), read_only=True) as con:
            existing_tables = {
                str(row[0])
                for row in con.execute(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'main'
                    """
                ).fetchall()
            }
            missing_tables = [t for t in REQUIRED_GOLD_TABLES if t not in existing_tables]
            if missing_tables:
                raise ReleaseGateError(
                    f"staging Gold DuckDB is missing required tables: {', '.join(missing_tables)}"
                )

            card_row = con.execute("SELECT COUNT(*) FROM dim_card").fetchone()
            print_row = con.execute("SELECT COUNT(*) FROM dim_card_print").fetchone()
            cards_count = int(card_row[0]) if card_row else 0
            prints_count = int(print_row[0]) if print_row else 0
            if cards_count < 1 or prints_count < 1:
                raise ReleaseGateError("staging Gold DuckDB has an empty card catalog")

            tourn_row = con.execute(
                """
                SELECT
                    COUNT(*) AS eligible_tournaments,
                    MIN(tournament_date) AS date_start,
                    MAX(tournament_date) AS date_end
                FROM dim_tournament
                WHERE is_eligible
                """
            ).fetchone()
            eligible_tournaments = int(tourn_row[0]) if tourn_row else 0
            date_start = _iso_date_or_none(tourn_row[1]) if tourn_row else None
            date_end = _iso_date_or_none(tourn_row[2]) if tourn_row else None

            entries_row = con.execute(
                "SELECT COUNT(*) FROM fct_entries WHERE is_eligible"
            ).fetchone()
            matches_row = con.execute(
                """
                SELECT COUNT(*)
                FROM fct_matches
                WHERE is_eligible AND perspective = 'p1'
                """
            ).fetchone()
            total_entries = int(entries_row[0]) if entries_row else 0
            total_matches = int(matches_row[0]) if matches_row else 0

            era_rows = con.execute(
                """
                SELECT format_era_id
                FROM dim_format_era
                ORDER BY era_order ASC
                """
            ).fetchall()
            format_eras = tuple(str(row[0]) for row in era_rows)
            latest_era_row = con.execute(
                """
                SELECT format_era_id
                FROM dim_format_era
                WHERE is_current_era
                ORDER BY era_order DESC
                LIMIT 1
                """
            ).fetchone()
            latest_format_era_id = (
                str(latest_era_row[0])
                if latest_era_row is not None
                else (format_eras[-1] if format_eras else None)
            )
    except ReleaseGateError:
        raise
    except (OSError, ValueError, duckdb.Error) as exc:
        raise ReleaseGateError(f"failed reading staging Gold DuckDB summary: {exc}") from exc

    return ReleaseDatasetSummary(
        date_start=date_start,
        date_end=date_end,
        eligible_tournaments=eligible_tournaments,
        total_entries=total_entries,
        total_matches=total_matches,
        cards=cards_count,
        card_prints=prints_count,
        format_eras=format_eras,
        latest_format_era_id=latest_format_era_id,
    )


def validate_ml_model_artifact(model_path: Path) -> ReleaseModelSummary:
    """Load, validate, and summarize a staged symmetric LightGBM artifact."""
    if not model_path.is_file():
        raise ReleaseGateError(f"staging ML model artifact not found: {model_path}")
    try:
        model = SymmetricLightGBMModel.load(model_path)
    except ModelArtifactError as exc:
        raise ReleaseGateError(f"staging ML model validation failed: {exc}") from exc

    benchmark = model.metadata.benchmark
    if benchmark is None:
        raise ReleaseGateError("staging ML model is missing Time-based Split benchmark metrics")

    for name, metrics in (
        ("raw_lookup", benchmark.raw_lookup),
        ("empirical_bayes", benchmark.empirical_bayes),
        ("linear_baseline", benchmark.linear_baseline),
        ("lightgbm", benchmark.lightgbm),
    ):
        for metric_name, val in (
            ("log_loss", metrics.log_loss),
            ("brier_score", metrics.brier_score),
            ("accuracy", metrics.accuracy),
        ):
            if not math.isfinite(val):
                raise ReleaseGateError(f"non-finite {name}.{metric_name} metric: {val}")
        if metrics.auc is not None and not math.isfinite(metrics.auc):
            raise ReleaseGateError(f"non-finite {name}.auc metric: {metrics.auc}")

    try:
        return ReleaseModelSummary.from_model_metadata(model.metadata)
    except ReleaseArtifactError as exc:
        raise ReleaseGateError(f"invalid ML model summary: {exc}") from exc


def _copy_file_atomic(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(f"{destination.name}{TEMPORARY_SUFFIX}")
    try:
        shutil.copy2(source, staging)
        os.replace(staging, destination)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return destination


def publish_release_bundle(
    staging_duckdb: Path,
    staging_model: Path,
    release_dir: Path,
    *,
    release_version: str | None = None,
    generated_at: str | None = None,
) -> ReleaseManifest:
    """Fail-Closed Release Gate: stage & verify full bundle before touching release_dir."""
    dataset_summary = extract_gold_dataset_summary(staging_duckdb)
    model_summary = validate_ml_model_artifact(staging_model)

    now_utc = datetime.now(UTC)
    effective_generated_at = generated_at or now_utc.isoformat()
    effective_version = release_version or now_utc.strftime("v%Y%m%d-%H%M%S")

    target_dir = Path(release_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    # Build and SHA-256 verify the complete new bundle inside an isolated staging subdir
    # first so any copy/I/O/checksum failure leaves any prior verified release untouched.
    bundle_staging = target_dir / f".staging-{uuid.uuid4().hex}"
    bundle_staging.mkdir(parents=True, exist_ok=True)
    try:
        staged_duckdb = _copy_file_atomic(
            staging_duckdb, bundle_staging / DEFAULT_DUCKDB_FILENAME
        )
        staged_model = _copy_file_atomic(
            staging_model, bundle_staging / DEFAULT_MODEL_FILENAME
        )
        manifest = ReleaseManifest(
            manifest_version=RELEASE_MANIFEST_VERSION,
            release_version=effective_version,
            generated_at=effective_generated_at,
            dataset=dataset_summary,
            model=model_summary,
            artifacts={
                "duckdb": describe_artifact_file(
                    staged_duckdb, filename=DEFAULT_DUCKDB_FILENAME
                ),
                "model": describe_artifact_file(
                    staged_model, filename=DEFAULT_MODEL_FILENAME
                ),
            },
        )
        staged_manifest = write_release_manifest(manifest, bundle_staging / MANIFEST_FILENAME)
        verify_release_bundle(bundle_staging, require_model=True)

        os.replace(staged_duckdb, target_dir / DEFAULT_DUCKDB_FILENAME)
        os.replace(staged_model, target_dir / DEFAULT_MODEL_FILENAME)
        os.replace(staged_manifest, target_dir / MANIFEST_FILENAME)
    finally:
        shutil.rmtree(bundle_staging, ignore_errors=True)

    return verify_release_bundle(target_dir, require_model=True)
