"""Public runtime seam for deck prediction and Meta retrieval."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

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
from .classify import classify_deck
from .deck_diagnosis import (
    DeckDiagnosisOptions,
    DeckDiagnosisQuery,
    DeckDiagnosisResult,
    DeckDiagnosisThresholds,
    deck_diagnosis_options_duckdb,
    diagnose_deck_duckdb,
)
from .features import deck_card_identity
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
from .predict import predict_win_rate

Confidence = Literal["high", "medium", "low", "unknown"]
ANALYSIS_SCHEMA_VERSION = 1
_T = TypeVar("_T")


class AnalysisArtifactError(RuntimeError):
    """A required analysis artifact is malformed or incompatible."""


@dataclass(frozen=True, slots=True)
class PredictionPolicy:
    similarity_threshold: float = 0.4
    min_matchup_games: int = 20
    high_confidence_games: int = 500
    high_confidence_coverage: float = 0.5
    medium_confidence_games: int = 100
    medium_confidence_coverage: float = 0.3
    matchup_result_limit: int = 5


@dataclass(frozen=True, slots=True)
class SourceSummary:
    tournaments: int
    matches: int
    archetypes_total: int
    archetypes_kept: int

    def __post_init__(self) -> None:
        values = (
            self.tournaments, self.matches,
            self.archetypes_total, self.archetypes_kept,
        )
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("source counts must be non-negative integers")
        if self.archetypes_kept > self.archetypes_total:
            raise ValueError("archetypes_kept cannot exceed archetypes_total")


@dataclass(frozen=True, slots=True)
class OverallRecord:
    wins: int
    games: int
    rate: float

    def __post_init__(self) -> None:
        if (type(self.wins) is not int or type(self.games) is not int
                or self.games < 0 or not 0 <= self.wins <= self.games):
            raise ValueError("overall wins must be between 0 and games")
        if (not isinstance(self.rate, (int, float))
                or isinstance(self.rate, bool) or not 0 <= self.rate <= 1):
            raise ValueError("overall rate must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class ArchetypeRecord:
    name: str
    players: int
    share: float
    overall: OverallRecord | None
    decklist: dict[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise ValueError("archetype name must be a string")
        if type(self.players) is not int or self.players < 0:
            raise ValueError("players must be a non-negative integer")
        if (not isinstance(self.share, (int, float))
                or isinstance(self.share, bool) or not 0 <= self.share <= 1):
            raise ValueError("share must be between 0 and 1")
        if not isinstance(self.decklist, dict):
            raise ValueError("decklist must be an object")


@dataclass(frozen=True, slots=True)
class MatchupCell:
    wins: int
    games: int

    def __post_init__(self) -> None:
        if (type(self.wins) is not int or type(self.games) is not int
                or self.games < 0 or not 0 <= self.wins <= self.games):
            raise ValueError("wins must be between 0 and games")


@dataclass(frozen=True, slots=True)
class AnalysisSnapshot:
    schema_version: int
    generated_at: str
    source: SourceSummary
    archetypes: dict[str, ArchetypeRecord]
    matchups: dict[str, dict[str, MatchupCell]]

    def __post_init__(self) -> None:
        try:
            datetime.fromisoformat(self.generated_at)
        except (TypeError, ValueError) as exc:
            raise ValueError("generated_at must be ISO-8601") from exc

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AnalysisSnapshot:
        version = data.get("schema_version")
        if type(version) is not int or version != ANALYSIS_SCHEMA_VERSION:
            raise AnalysisArtifactError(
                f"unsupported analysis schema version {version}"
            )
        try:
            source_data = data["source"]
            archetype_data = data["archetypes"]
            matchup_data = data["matchups"]
            if not isinstance(source_data, dict):
                raise ValueError("source must be an object")
            if not isinstance(archetype_data, dict):
                raise ValueError("archetypes must be an object")
            if not isinstance(matchup_data, dict):
                raise ValueError("matchups must be an object")
            source = SourceSummary(**source_data)
            archetypes = {
                deck_id: ArchetypeRecord(
                    name=row.get("name", deck_id),
                    players=row["players"],
                    share=row["share"],
                    overall=(OverallRecord(**row["overall"])
                             if row["overall"] is not None else None),
                    decklist=row["decklist"],
                )
                for deck_id, row in archetype_data.items()
            }
            matchups = {
                deck_id: {
                    opponent: MatchupCell(**cell)
                    for opponent, cell in opponents.items()
                }
                for deck_id, opponents in matchup_data.items()
            }
            return cls(
                schema_version=data["schema_version"],
                generated_at=data["generated_at"],
                source=source,
                archetypes=archetypes,
                matchups=matchups,
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise AnalysisArtifactError(
                f"invalid analysis snapshot: {exc}"
            ) from exc


@dataclass(frozen=True, slots=True)
class ArchetypeIdentity:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class MatchupSummary:
    opponent: str
    name: str
    rate: float
    games: int
    share: float


@dataclass(frozen=True, slots=True)
class Prediction:
    archetype: ArchetypeIdentity | None
    similarity: float
    win_rate: float | None
    ml_win_rate: float | None
    coverage: float
    games: int
    confidence: Confidence
    message: str | None = None
    best: tuple[MatchupSummary, ...] = field(default_factory=tuple)
    worst: tuple[MatchupSummary, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class MetaArchetype:
    id: str
    name: str
    share: float
    players: int
    win_rate: float | None
    games: int


@dataclass(frozen=True, slots=True)
class MetaSnapshot:
    generated_at: str
    source: SourceSummary
    archetypes: tuple[MetaArchetype, ...]


class AnalysisEngine:
    """Compose Gold DuckDB queries, classification, table prediction, optional ML, and policy."""

    def __init__(
        self,
        snapshot: AnalysisSnapshot | None = None,
        *,
        card_index: dict[str, dict[str, Any]] | None = None,
        predictor: Any = None,
        policy: PredictionPolicy | None = None,
        duckdb_path: Path | str | None = None,
        model_path: Path | str | None = None,
        matchup_model: Any = None,
    ) -> None:
        self._snapshot = snapshot
        self._card_index = card_index or {}
        self._predictor = predictor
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
        snapshot: AnalysisSnapshot | None = None,
        card_index: dict[str, dict[str, Any]] | None = None,
        predictor: Any = None,
        policy: PredictionPolicy | None = None,
        model_path: Path | str | None = None,
        matchup_model: Any = None,
    ) -> AnalysisEngine:
        return cls(
            snapshot,
            card_index=card_index,
            predictor=predictor,
            policy=policy,
            duckdb_path=duckdb_path,
            model_path=model_path,
            matchup_model=matchup_model,
        )

    def _require_snapshot(self) -> AnalysisSnapshot:
        if self._snapshot is None:
            raise AnalysisArtifactError("analysis snapshot is not configured")
        return self._snapshot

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

    def predict(self, deck: dict[str, Any] | list[dict[str, Any]]) -> Prediction:
        snapshot = self._require_snapshot()
        decklist = self._normalize_decklist(deck)
        references = {
            deck_id: row.decklist
            for deck_id, row in snapshot.archetypes.items()
            if row.decklist
        }
        archetype_id, similarity = classify_deck(decklist, references)
        ml_win_rate = self._ml_win_rate(decklist)
        if archetype_id is None or similarity < self._policy.similarity_threshold:
            return Prediction(
                archetype=None,
                similarity=round(similarity, 3),
                win_rate=None,
                ml_win_rate=ml_win_rate,
                coverage=0.0,
                games=0,
                confidence="unknown",
                message="認不出對應原型(自製或資料外牌組）;查表無法預測,"
                        "以下為 ML 模型的估計(僅供參考)。",
            )

        matchup_data = {
            deck_id: {
                opponent: {"wins": cell.wins, "games": cell.games}
                for opponent, cell in opponents.items()
            }
            for deck_id, opponents in snapshot.matchups.items()
        }
        shares = {
            deck_id: row.share
            for deck_id, row in snapshot.archetypes.items()
        }
        result = predict_win_rate(
            archetype_id,
            matchup_data,
            shares,
            min_games=self._policy.min_matchup_games,
        )
        return Prediction(
            archetype=ArchetypeIdentity(
                archetype_id, snapshot.archetypes[archetype_id].name
            ),
            similarity=round(similarity, 3),
            win_rate=result["win_rate"],
            ml_win_rate=ml_win_rate,
            coverage=result["coverage"],
            games=result["games"],
            confidence=self._confidence(result["games"], result["coverage"]),
            best=self._matchup_rows(result["best"]),
            worst=self._matchup_rows(result["worst"]),
        )

    def meta(self) -> MetaSnapshot:
        snapshot = self._require_snapshot()
        rows = []
        for deck_id, archetype in snapshot.archetypes.items():
            rows.append(
                MetaArchetype(
                    id=deck_id,
                    name=archetype.name,
                    share=archetype.share,
                    players=archetype.players,
                    win_rate=(archetype.overall.rate if archetype.overall else None),
                    games=(archetype.overall.games if archetype.overall else 0),
                )
            )
        rows.sort(key=lambda row: row.share, reverse=True)
        return MetaSnapshot(
            generated_at=snapshot.generated_at,
            source=snapshot.source,
            archetypes=tuple(rows),
        )

    def _matchup_rows(self, rows: list[dict[str, Any]]) -> tuple[MatchupSummary, ...]:
        snapshot = self._require_snapshot()
        return tuple(
            MatchupSummary(
                opponent=row["opponent"],
                name=snapshot.archetypes.get(
                    row["opponent"],
                    ArchetypeRecord(row["opponent"], 0, 0.0, None, {}),
                ).name,
                rate=row["rate"],
                games=row["games"],
                share=row["share"],
            )
            for row in rows[: self._policy.matchup_result_limit]
        )

    def _confidence(self, games: int, coverage: float) -> Confidence:
        if (games >= self._policy.high_confidence_games
                and coverage >= self._policy.high_confidence_coverage):
            return "high"
        if (games >= self._policy.medium_confidence_games
                and coverage >= self._policy.medium_confidence_coverage):
            return "medium"
        return "low"

    def _ml_win_rate(self, decklist: dict[str, Any]) -> float | None:
        if self._predictor is None or not self._card_index or self._snapshot is None:
            return None
        shares = {
            deck_id: row.share
            for deck_id, row in self._snapshot.archetypes.items()
        }
        return self._predictor.predict(decklist, self._card_index, shares)

    def _normalize_decklist(
        self, deck: dict[str, Any] | list[dict[str, Any]]
    ) -> dict[str, Any]:
        if isinstance(deck, dict):
            return deck
        pokemon: list[dict[str, Any]] = []
        trainer: list[dict[str, Any]] = []
        for card in deck:
            card_id = deck_card_identity(card)
            info = self._card_index.get(card_id)
            target = trainer if info and info.get("card_type") == "trainer" else pokemon
            target.append(card)
        return {"pokemon": pokemon, "trainer": trainer}
