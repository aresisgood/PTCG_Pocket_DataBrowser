"""Dagster configurable resources for pipeline paths, ingestion options, and ML training."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from dagster import ConfigurableResource

from analysis.matchup_matrix import DEFAULT_MATCHUP_PRIOR_STRENGTH
from project_config import BRONZE_DIR, DATA_DIR, DBT_PROJECT_DIR, RELEASE_DIR
from scraper.bronze_tournaments import TournamentBronzeOptions
from scraper.card_catalog import CardCollectionOptions, CardSource, HttpCardSource
from scraper.tournament_dataset import (
    DEFAULT_BACKFILL_DAYS,
    DEFAULT_MAX_PAGES,
    DEFAULT_PAGE_SIZE,
    HttpTournamentSource,
    TournamentSource,
)


class PipelinePathsResource(ConfigurableResource):
    """Filesystem layout for Bronze ingestion, staging Gold/ML build, and Release publication."""

    data_dir: str = str(DATA_DIR)
    bronze_dir: str = str(BRONZE_DIR)
    staging_dir: str = str(DATA_DIR / "staging")
    release_dir: str = str(RELEASE_DIR)
    dbt_project_dir: str = str(DBT_PROJECT_DIR)
    dbt_target_dir: str | None = None
    release_version: str | None = None

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)

    @property
    def bronze_path(self) -> Path:
        return Path(self.bronze_dir)

    @property
    def bronze_cards_parquet_path(self) -> Path:
        return self.bronze_path / "cards.parquet"

    @property
    def staging_path(self) -> Path:
        return Path(self.staging_dir)

    @property
    def staging_duckdb_path(self) -> Path:
        return self.staging_path / "analytics.duckdb"

    @property
    def staging_model_path(self) -> Path:
        return self.staging_path / "model.joblib"

    @property
    def release_path(self) -> Path:
        return Path(self.release_dir)

    @property
    def dbt_project_path(self) -> Path:
        return Path(self.dbt_project_dir)

    def dbt_env_vars(self) -> dict[str, str]:
        """Return environment variables consumed by dbt profiles.yml and sources.yml."""
        return {
            "PTCG_BRONZE_CARDS_PARQUET": self.bronze_cards_parquet_path.resolve().as_posix(),
            "PTCG_BRONZE_TOURNAMENTS_PARQUET": (
                self.bronze_path.resolve() / "tournaments" / "year_month=*" / "data.parquet"
            ).as_posix(),
            "PTCG_BRONZE_ENTRIES_PARQUET": (
                self.bronze_path.resolve() / "entries" / "year_month=*" / "data.parquet"
            ).as_posix(),
            "PTCG_BRONZE_ENTRY_CARDS_PARQUET": (
                self.bronze_path.resolve() / "entry_cards" / "year_month=*" / "data.parquet"
            ).as_posix(),
            "PTCG_BRONZE_MATCHES_PARQUET": (
                self.bronze_path.resolve() / "matches" / "year_month=*" / "data.parquet"
            ).as_posix(),
            "PTCG_DUCKDB_PATH": self.staging_duckdb_path.resolve().as_posix(),
        }


class CardIngestionConfigResource(ConfigurableResource):
    """Configuration for incremental Card Print catalog ingestion."""

    incremental: bool = True
    resume: bool = True
    concurrency: int = 4
    save_every: int = 50
    only_set: str | None = None
    test_mode: bool = False
    allow_shrink: bool = False
    fail_on_failures: bool = True

    def to_options(self) -> CardCollectionOptions:
        return CardCollectionOptions(
            test_mode=self.test_mode,
            only_set=self.only_set,
            resume=self.resume,
            incremental=self.incremental,
            concurrency=self.concurrency,
            save_every=self.save_every,
            allow_shrink=self.allow_shrink,
        )


class TournamentIngestionConfigResource(ConfigurableResource):
    """Configuration for incremental Bronze tournament ingestion."""

    after: str | None = None
    before: str | None = None
    lookback_days: int | None = DEFAULT_BACKFILL_DAYS
    reference_date: str | None = None
    min_players: int = 0
    max_tournaments: int | None = None
    page_size: int = DEFAULT_PAGE_SIZE
    max_pages: int = DEFAULT_MAX_PAGES
    fail_on_failures: bool = True

    def to_options(self) -> TournamentBronzeOptions:
        ref_date = date.fromisoformat(self.reference_date) if self.reference_date else None
        effective_lookback = None if self.after is not None else self.lookback_days
        return TournamentBronzeOptions(
            after=self.after,
            before=self.before,
            lookback_days=effective_lookback,
            reference_date=ref_date,
            min_players=self.min_players,
            max_tournaments=self.max_tournaments,
            page_size=self.page_size,
            max_pages=self.max_pages,
        )


class ModelTrainingConfigResource(ConfigurableResource):
    """Hyperparameters and evaluation configuration for symmetric LightGBM training."""

    format_era_id: str | None = None
    test_fraction: float = 0.2
    split_date: str | None = None
    prior_strength: float = DEFAULT_MATCHUP_PRIOR_STRENGTH
    max_pokemon_cards: int = 24
    max_trainer_cards: int = 16
    min_card_entries: int = 1
    random_state: int = 42


class CardSourceProvider:
    """Resource adapter providing a CardSource (live HTTP by default, injectable in tests)."""

    def __init__(self, source: CardSource | None = None) -> None:
        self._source = source

    @contextmanager
    def open(self) -> Iterator[CardSource]:
        if self._source is not None:
            yield self._source
            return
        with HttpCardSource() as live:
            yield live


class TournamentSourceProvider:
    """Resource adapter providing a TournamentSource (live HTTP by default, injectable in tests)."""

    def __init__(self, source: TournamentSource | None = None) -> None:
        self._source = source

    @contextmanager
    def open(self) -> Iterator[TournamentSource]:
        if self._source is not None:
            yield self._source
            return
        with HttpTournamentSource() as live:
            yield live
