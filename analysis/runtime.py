"""Public runtime seam for Gold DuckDB analytics and stateless deck diagnosis."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import duckdb

from .archetype_deep_dive import (
    ArchetypeDeepDiveOptions,
    ArchetypeDetail,
    ArchetypeDetailQuery,
    archetype_deep_dive_options_duckdb,
    archetype_detail_duckdb,
)
from .card_catalog import (
    CardDetail,
    CardFilterOptions,
    CardSearchPage,
    CardSearchQuery,
    card_filter_options_duckdb,
    get_card_detail_duckdb,
    search_cards_duckdb,
    validate_gold_card_tables,
)
from .deck_diagnosis import (
    DeckDiagnosisOptions,
    DeckDiagnosisQuery,
    DeckDiagnosisResult,
    DeckDiagnosisThresholds,
    deck_diagnosis_options_duckdb,
    diagnose_deck_duckdb,
)
from .matchup_matrix import (
    MatchupMatrix,
    MatchupMatrixQuery,
    matchup_matrix_duckdb,
)
from .meta_overview import (
    MetaFilterOptions,
    MetaOverview,
    MetaQuery,
    MetaTrends,
    meta_filter_options_duckdb,
    meta_overview_duckdb,
    meta_trends_duckdb,
)

_T = TypeVar("_T")


class AnalysisArtifactError(RuntimeError):
    """A required analysis artifact is malformed or incompatible."""


@dataclass(frozen=True, slots=True)
class PredictionPolicy:
    similarity_threshold: float = 0.4
    high_confidence_games: int = 500
    high_confidence_coverage: float = 0.5
    medium_confidence_games: int = 100
    medium_confidence_coverage: float = 0.3
    matchup_result_limit: int = 5


class AnalysisEngine:
    """Unified read-only runtime seam backed by verified Gold DuckDB and optional LightGBM model."""

    def __init__(
        self,
        *,
        policy: PredictionPolicy | None = None,
        duckdb_path: Path | str | None = None,
        model_path: Path | str | None = None,
        matchup_model: Any = None,
    ) -> None:
        self._policy = policy or PredictionPolicy()
        self._duckdb_path: Path | None = None
        self._matchup_model: Any = matchup_model
        if duckdb_path is not None:
            resolved = Path(duckdb_path)
            try:
                validate_gold_card_tables(resolved)
            except (OSError, ValueError, duckdb.Error) as exc:
                raise AnalysisArtifactError(
                    f"invalid Gold DuckDB artifact {resolved}: {exc}"
                ) from exc
            self._duckdb_path = resolved
        if self._matchup_model is None and model_path is not None:
            resolved_model = Path(model_path)
            if resolved_model.is_file():
                from .matchup_model import SymmetricLightGBMModel

                self._matchup_model = SymmetricLightGBMModel.load(resolved_model)

    @classmethod
    def from_duckdb(
        cls,
        duckdb_path: Path | str,
        *,
        policy: PredictionPolicy | None = None,
        model_path: Path | str | None = None,
        matchup_model: Any = None,
    ) -> AnalysisEngine:
        return cls(
            policy=policy,
            duckdb_path=duckdb_path,
            model_path=model_path,
            matchup_model=matchup_model,
        )

    def _require_duckdb(self) -> Path:
        if self._duckdb_path is None:
            raise AnalysisArtifactError("Gold DuckDB path is not configured")
        return self._duckdb_path

    def _run_duckdb_query(self, label: str, fn: Callable[[Path], _T]) -> _T:
        db_path = self._require_duckdb()
        try:
            return fn(db_path)
        except (OSError, ValueError, duckdb.Error) as exc:
            raise AnalysisArtifactError(f"{label} query failed: {exc}") from exc

    def search_cards(self, query: CardSearchQuery | None = None) -> CardSearchPage:
        effective = query or CardSearchQuery()
        return self._run_duckdb_query(
            "card catalog",
            lambda db_path: search_cards_duckdb(db_path, effective),
        )

    def get_card_detail(self, card_id: str) -> CardDetail | None:
        return self._run_duckdb_query(
            "card detail",
            lambda db_path: get_card_detail_duckdb(db_path, card_id),
        )

    def card_filter_options(self) -> CardFilterOptions:
        return self._run_duckdb_query(
            "card filter options",
            card_filter_options_duckdb,
        )

    def meta_filter_options(self) -> MetaFilterOptions:
        return self._run_duckdb_query(
            "meta filter options",
            meta_filter_options_duckdb,
        )

    def meta_overview(self, query: MetaQuery | None = None) -> MetaOverview:
        effective = query or MetaQuery()
        return self._run_duckdb_query(
            "meta overview",
            lambda db_path: meta_overview_duckdb(db_path, effective),
        )

    def meta_trends(
        self,
        query: MetaQuery | None = None,
        *,
        archetype_ids: Sequence[str] | None = None,
    ) -> MetaTrends:
        effective = query or MetaQuery()
        return self._run_duckdb_query(
            "meta trends",
            lambda db_path: meta_trends_duckdb(
                db_path, effective, archetype_ids=archetype_ids
            ),
        )

    def archetype_deep_dive_options(
        self,
        *,
        format_era_id: str | None = None,
    ) -> ArchetypeDeepDiveOptions:
        return self._run_duckdb_query(
            "archetype deep dive options",
            lambda db_path: archetype_deep_dive_options_duckdb(
                db_path, format_era_id=format_era_id
            ),
        )

    def archetype_detail(
        self,
        query: ArchetypeDetailQuery,
    ) -> ArchetypeDetail | None:
        return self._run_duckdb_query(
            "archetype detail",
            lambda db_path: archetype_detail_duckdb(db_path, query),
        )

    def matchup_matrix(
        self,
        query: MatchupMatrixQuery | None = None,
    ) -> MatchupMatrix:
        effective = query or MatchupMatrixQuery()
        return self._run_duckdb_query(
            "matchup matrix",
            lambda db_path: matchup_matrix_duckdb(db_path, effective),
        )

    def deck_diagnosis_options(self) -> DeckDiagnosisOptions:
        return self._run_duckdb_query(
            "deck diagnosis options",
            deck_diagnosis_options_duckdb,
        )

    def diagnose_deck(
        self,
        query: DeckDiagnosisQuery,
    ) -> DeckDiagnosisResult:
        policy = self._policy
        thresholds = DeckDiagnosisThresholds(
            similarity_threshold=policy.similarity_threshold,
            high_confidence_matches=policy.high_confidence_games,
            high_confidence_coverage=policy.high_confidence_coverage,
            medium_confidence_matches=policy.medium_confidence_games,
            medium_confidence_coverage=policy.medium_confidence_coverage,
            matchup_result_limit=policy.matchup_result_limit,
        )
        return self._run_duckdb_query(
            "deck diagnosis",
            lambda db_path: diagnose_deck_duckdb(
                db_path,
                query,
                thresholds=thresholds,
                matchup_model=self._matchup_model,
            ),
        )
