"""Stateless PTCG Pocket deck validation, weighted classification, and calibrated prediction."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import duckdb

from .deck_codec import DeckCardInput
from .matchup_features import CatalogCardMeta, load_catalog_card_meta_duckdb
from .matchup_matrix import (
    DEFAULT_MATCHUP_PRIOR_STRENGTH,
    _validate_prior_strength,
    empirical_bayes_win_rate,
    wilson_ci_95,
)
from .meta_overview import VALID_TIERS, FormatEraOption, TournamentTierFilter
from .model_types import MatchupModelMetadata, MlMetaPrediction, ShapAttribution

REQUIRED_DECK_SIZE = 20
MAX_COPIES_PER_CARD_NAME = 2
MIN_BASIC_POKEMON = 1

DeckViolationCode = Literal[
    "invalid_deck_size",
    "card_name_limit_exceeded",
    "missing_basic_pokemon",
    "unknown_card",
]
DiagnosisConfidence = Literal["high", "medium", "low", "unknown"]

_REQUIRED_DIAGNOSIS_TABLES = frozenset(
    {
        "dim_card",
        "dim_card_print",
        "dim_format_era",
        "dim_tournament",
        "mart_meta_summary",
        "mart_archetype_consensus",
        "mart_matchups",
    }
)

_ML_UNAVAILABLE_MESSAGE = (
    "目前尚未載入非線性 ML 對戰模型，已優雅降級為 Empirical Bayes 校準查表診斷。"
)
_ML_LIMITATION_MESSAGE = (
    "誠實限制標註：ML 預估係以歷史合格賽事之 20 張 Submitted Decklist 特徵與對稱 LightGBM "
    "模型推估對當前環境 Consensus Decklist 的平均勝率，無法捕捉未見新卡特效、"
    "牌手操作差距或先後手運氣，建議搭配上方 Empirical Bayes 校準對戰表一併判讀。"
)
_ML_INVALID_DECK_MESSAGE = "牌組未通過構築規則驗證，未執行非線性 ML 模型勝率預估。"
_ML_NO_META_OPPONENTS_MESSAGE = (
    "目前篩選的 Format Era／賽事層級尚無足夠的對手 Consensus Decklist，無法執行 ML 環境勝率推估。"
)
_PRINT_ID_RE = re.compile(r"^([A-Za-z0-9-]+?)[-\s/](0*)([0-9]+[A-Za-z]*)$")


class _MatchupPredictorProtocol(Protocol):
    @property
    def metadata(self) -> MatchupModelMetadata: ...

    def predict_against_meta(
        self,
        deck_counts: Mapping[str, float],
        opponent_decks: Mapping[str, Mapping[str, float]],
        opponent_shares: Mapping[str, float],
        catalog: Mapping[str, CatalogCardMeta],
        *,
        top_k_shap: int = 10,
    ) -> MlMetaPrediction | None: ...


@dataclass(frozen=True, slots=True)
class DeckDiagnosisThresholds:
    """Policy thresholds controlling classification acceptance, confidence, and output limits."""

    similarity_threshold: float = 0.4
    high_confidence_matches: int = 500
    high_confidence_coverage: float = 0.5
    medium_confidence_matches: int = 100
    medium_confidence_coverage: float = 0.3
    matchup_result_limit: int = 5


@dataclass(frozen=True, slots=True)
class DeckRuleViolation:
    """Structured PTCG Pocket deck-building rule violation."""

    code: DeckViolationCode
    message: str
    card_name: str | None = None
    identifier: str | None = None
    actual: int | None = None
    expected: int | None = None


@dataclass(frozen=True, slots=True)
class DeckValidationResult:
    """Validation summary for a submitted decklist."""

    is_valid: bool
    total_cards: int
    known_cards: int
    basic_pokemon_count: int
    violations: tuple[DeckRuleViolation, ...]


@dataclass(frozen=True, slots=True)
class NormalizedDeckCard:
    """Catalog-resolved deck entry aggregated to deduplicated functional Card granularity."""

    card_id: str
    card_name: str
    card_type: str
    trainer_type: str
    element: str
    stage: str
    is_basic_pokemon: bool
    canonical_print_id: str
    canonical_image_url: str
    count: int
    source_identifiers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArchetypeMatchCandidate:
    """Ranked candidate Archetype from Consensus Decklist weighted similarity."""

    archetype_id: str
    archetype_name: str
    similarity: float
    archetype_entries: int


@dataclass(frozen=True, slots=True)
class CalibratedMatchupSummary:
    """Empirical Bayes calibrated matchup row for best/worst breakdown."""

    opponent_archetype_id: str
    opponent_archetype_name: str
    opponent_meta_share: float
    wins: int
    losses: int
    draws: int
    decisive_matches: int
    observed_non_mirror_win_rate: float | None
    calibrated_win_rate: float
    ci_lower: float
    ci_upper: float
    draw_rate: float | None


@dataclass(frozen=True, slots=True)
class DeckDiagnosisOptions:
    """Available Format Eras and tournament tiers for stateless deck diagnosis."""

    eras: tuple[FormatEraOption, ...]
    default_format_era_id: str | None
    tiers: tuple[TournamentTierFilter, ...]


@dataclass(frozen=True, slots=True)
class DeckDiagnosisQuery:
    """Input query for stateless deck diagnosis."""

    cards: tuple[DeckCardInput, ...]
    format_era_id: str | None = None
    tournament_tier: TournamentTierFilter = "all"
    prior_strength: float | None = None
    min_matchup_matches: int = 1
    allow_invalid_deck_prediction: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.cards, tuple):
            raise ValueError("cards must be a tuple of DeckCardInput")
        if any(not isinstance(card, DeckCardInput) for card in self.cards):
            raise ValueError("every item in cards must be a DeckCardInput")
        if self.tournament_tier not in VALID_TIERS:
            raise ValueError(f"tournament_tier must be one of {VALID_TIERS}")
        if self.prior_strength is not None:
            _validate_prior_strength(self.prior_strength)
        if type(self.min_matchup_matches) is not int or self.min_matchup_matches < 1:
            raise ValueError("min_matchup_matches must be a positive integer")


@dataclass(frozen=True, slots=True)
class DeckDiagnosisResult:
    """Complete stateless deck validation, weighted classification, and calibrated prediction."""

    format_era_id: str | None
    era_name: str | None
    tournament_tier: TournamentTierFilter
    prior_strength: float
    validation: DeckValidationResult
    normalized_cards: tuple[NormalizedDeckCard, ...]
    archetype_id: str | None
    archetype_name: str | None
    similarity: float
    candidates: tuple[ArchetypeMatchCandidate, ...]
    calibrated_win_rate: float | None
    meta_coverage: float
    supporting_matches: int
    confidence: DiagnosisConfidence
    message: str | None
    best_matchups: tuple[CalibratedMatchupSummary, ...]
    worst_matchups: tuple[CalibratedMatchupSummary, ...]
    ml_available: bool = False
    ml_win_rate: float | None = None
    ml_message: str | None = _ML_UNAVAILABLE_MESSAGE
    ml_shap_attributions: tuple[ShapAttribution, ...] = ()
    ml_opponents_evaluated: int = 0
    ml_meta_coverage: float = 0.0
    ml_model_metadata: MatchupModelMetadata | None = None


@dataclass(frozen=True, slots=True)
class _CatalogCardInfo:
    card_id: str
    card_name: str
    card_type: str
    trainer_type: str
    element: str
    stage: str
    is_basic_pokemon: bool
    canonical_print_id: str
    canonical_image_url: str


@dataclass(frozen=True, slots=True)
class _ConsensusProfile:
    archetype_id: str
    archetype_name: str
    archetype_entries: int
    card_weights: dict[str, float]


@dataclass(frozen=True, slots=True)
class _CalibratedPrediction:
    calibrated_win_rate: float | None
    meta_coverage: float
    supporting_matches: int
    best_matchups: tuple[CalibratedMatchupSummary, ...]
    worst_matchups: tuple[CalibratedMatchupSummary, ...]


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _canonical_lookup_keys(identifier: str) -> tuple[str, ...]:
    cleaned = identifier.strip()
    keys = [cleaned.lower()]
    normalized_sep = re.sub(r"[\s/]+", "-", cleaned)
    if normalized_sep.lower() != keys[0]:
        keys.append(normalized_sep.lower())
    match = _PRINT_ID_RE.match(cleaned)
    if match:
        set_part, _zeros, number_part = match.groups()
        stripped_key = f"{set_part}-{number_part}".lower()
        if stripped_key not in keys:
            keys.append(stripped_key)
    return tuple(keys)


def _ensure_diagnosis_tables(con: duckdb.DuckDBPyConnection) -> None:
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        """
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    missing = sorted(_REQUIRED_DIAGNOSIS_TABLES - existing)
    if missing:
        raise ValueError(
            f"Gold DuckDB missing required deck diagnosis tables: {', '.join(missing)}"
        )


def _fetch_diagnosis_eras(
    con: duckdb.DuckDBPyConnection,
) -> tuple[tuple[FormatEraOption, ...], str | None]:
    era_rows = con.execute(
        """
        WITH eligible_counts AS (
            SELECT
                format_era_id,
                COUNT(DISTINCT tournament_id) AS eligible_tournaments
            FROM dim_tournament
            WHERE is_eligible
            GROUP BY format_era_id
        ),
        consensus_eras AS (
            SELECT
                format_era_id,
                COUNT(DISTINCT archetype_id) AS archetype_count
            FROM mart_archetype_consensus
            GROUP BY format_era_id
        )
        SELECT
            e.format_era_id,
            e.era_name,
            e.era_order,
            e.era_start_date,
            e.era_end_date,
            e.is_current_era,
            COALESCE(ec.eligible_tournaments, 0) AS eligible_tournaments,
            COALESCE(ce.archetype_count, 0) AS archetype_count
        FROM dim_format_era AS e
        LEFT JOIN eligible_counts AS ec
            ON e.format_era_id = ec.format_era_id
        LEFT JOIN consensus_eras AS ce
            ON e.format_era_id = ce.format_era_id
        ORDER BY e.era_order ASC
        """
    ).fetchall()

    eras = tuple(
        FormatEraOption(
            format_era_id=str(row[0]),
            era_name=str(row[1]),
            era_order=int(row[2]),
            era_start_date=row[3],
            era_end_date=row[4],
            is_current_era=bool(row[5]),
            eligible_tournaments=int(row[6]),
        )
        for row in era_rows
    )
    eras_with_consensus = [str(row[0]) for row in era_rows if int(row[7]) > 0]
    if eras_with_consensus:
        default_era: str | None = eras_with_consensus[-1]
    elif eras:
        default_era = eras[-1].format_era_id
    else:
        default_era = None
    return eras, default_era


def _resolve_prior_strength(
    con: duckdb.DuckDBPyConnection,
    requested: float | None,
) -> float:
    if requested is not None:
        return _validate_prior_strength(requested)
    row = con.execute("SELECT MIN(prior_strength) FROM mart_matchups").fetchone()
    if row is not None and row[0] is not None:
        return _validate_prior_strength(float(row[0]))
    return DEFAULT_MATCHUP_PRIOR_STRENGTH


def _load_catalog_lookup(
    con: duckdb.DuckDBPyConnection,
) -> tuple[dict[str, _CatalogCardInfo], dict[str, _CatalogCardInfo]]:
    card_rows = con.execute(
        """
        SELECT
            card_id,
            card_name,
            card_type,
            trainer_type,
            element,
            stage,
            is_basic_pokemon,
            canonical_print_id,
            canonical_image_url
        FROM dim_card
        """
    ).fetchall()
    by_card_id: dict[str, _CatalogCardInfo] = {}
    for row in card_rows:
        info = _CatalogCardInfo(
            card_id=str(row[0]),
            card_name=str(row[1]),
            card_type=str(row[2]),
            trainer_type=str(row[3] or ""),
            element=str(row[4] or ""),
            stage=str(row[5] or ""),
            is_basic_pokemon=bool(row[6]),
            canonical_print_id=str(row[7]),
            canonical_image_url=str(row[8] or ""),
        )
        by_card_id[info.card_id.lower()] = info

    print_rows = con.execute("SELECT print_id, card_id FROM dim_card_print").fetchall()
    by_print_id: dict[str, _CatalogCardInfo] = {}
    for row in print_rows:
        card_info = by_card_id.get(str(row[1]).lower())
        if card_info is not None:
            by_print_id[str(row[0]).lower()] = card_info
    return by_card_id, by_print_id


def _resolve_and_validate_deck(
    cards: tuple[DeckCardInput, ...],
    by_card_id: dict[str, _CatalogCardInfo],
    by_print_id: dict[str, _CatalogCardInfo],
) -> tuple[DeckValidationResult, tuple[NormalizedDeckCard, ...]]:
    total_cards = 0
    known_cards = 0
    violations: list[DeckRuleViolation] = []
    counts_by_card_id: dict[str, int] = defaultdict(int)
    sources_by_card_id: dict[str, list[str]] = defaultdict(list)
    info_by_card_id: dict[str, _CatalogCardInfo] = {}
    counts_by_name: dict[str, int] = defaultdict(int)
    display_name_by_key: dict[str, str] = {}

    for item in cards:
        raw_id = item.identifier.strip()
        total_cards += item.count
        resolved: _CatalogCardInfo | None = None
        for key in _canonical_lookup_keys(raw_id):
            resolved = by_print_id.get(key) or by_card_id.get(key)
            if resolved is not None:
                break
        if resolved is None:
            violations.append(
                DeckRuleViolation(
                    code="unknown_card",
                    message=f"查無此卡：`{raw_id}`（{item.count} 張）不存在於目前卡庫中。",
                    identifier=raw_id,
                    actual=item.count,
                )
            )
            continue

        known_cards += item.count
        counts_by_card_id[resolved.card_id] += item.count
        info_by_card_id[resolved.card_id] = resolved
        if raw_id not in sources_by_card_id[resolved.card_id]:
            sources_by_card_id[resolved.card_id].append(raw_id)

        name_key = resolved.card_name.strip().lower()
        counts_by_name[name_key] += item.count
        display_name_by_key.setdefault(name_key, resolved.card_name)

    if total_cards != REQUIRED_DECK_SIZE:
        direction = "不足" if total_cards < REQUIRED_DECK_SIZE else "超過"
        violations.append(
            DeckRuleViolation(
                code="invalid_deck_size",
                message=(
                    f"牌組總張數為 {total_cards} 張（{direction}規定），"
                    f"PTCG Pocket 必須剛好為 {REQUIRED_DECK_SIZE} 張。"
                ),
                actual=total_cards,
                expected=REQUIRED_DECK_SIZE,
            )
        )

    for name_key in sorted(counts_by_name):
        name_count = counts_by_name[name_key]
        if name_count > MAX_COPIES_PER_CARD_NAME:
            display_name = display_name_by_key[name_key]
            violations.append(
                DeckRuleViolation(
                    code="card_name_limit_exceeded",
                    message=(
                        f"同名卡「{display_name}」跨所有 Card 與異畫 Card Print 合計 "
                        f"{name_count} 張，超過上限 {MAX_COPIES_PER_CARD_NAME} 張。"
                    ),
                    card_name=display_name,
                    actual=name_count,
                    expected=MAX_COPIES_PER_CARD_NAME,
                )
            )

    basic_pokemon_count = sum(
        count
        for card_id, count in counts_by_card_id.items()
        if info_by_card_id[card_id].is_basic_pokemon
    )
    if basic_pokemon_count < MIN_BASIC_POKEMON:
        violations.append(
            DeckRuleViolation(
                code="missing_basic_pokemon",
                message="牌組缺少 Basic 寶可夢，PTCG Pocket 牌組至少必須包含 1 張 Basic 寶可夢。",
                actual=basic_pokemon_count,
                expected=MIN_BASIC_POKEMON,
            )
        )

    normalized_cards = tuple(
        NormalizedDeckCard(
            card_id=info.card_id,
            card_name=info.card_name,
            card_type=info.card_type,
            trainer_type=info.trainer_type,
            element=info.element,
            stage=info.stage,
            is_basic_pokemon=info.is_basic_pokemon,
            canonical_print_id=info.canonical_print_id,
            canonical_image_url=info.canonical_image_url,
            count=counts_by_card_id[card_id],
            source_identifiers=tuple(sources_by_card_id[card_id]),
        )
        for card_id, info in sorted(
            info_by_card_id.items(),
            key=lambda kv: (
                0 if kv[1].card_type == "pokemon" else 1,
                0 if kv[1].is_basic_pokemon else 1,
                kv[1].card_name,
                kv[0],
            ),
        )
    )

    validation = DeckValidationResult(
        is_valid=len(violations) == 0,
        total_cards=total_cards,
        known_cards=known_cards,
        basic_pokemon_count=basic_pokemon_count,
        violations=tuple(violations),
    )
    return validation, normalized_cards


def _load_era_consensus_profiles(
    con: duckdb.DuckDBPyConnection,
    era_id: str,
) -> tuple[_ConsensusProfile, ...]:
    rows = con.execute(
        """
        SELECT
            archetype_id,
            archetype_name,
            archetype_entries,
            card_id,
            adoption_rate,
            avg_copies_overall
        FROM mart_archetype_consensus
        WHERE format_era_id = ?
        ORDER BY archetype_id ASC, card_id ASC
        """,
        [era_id],
    ).fetchall()

    grouped_weights: dict[str, dict[str, float]] = defaultdict(dict)
    meta_by_arch: dict[str, tuple[str, int]] = {}
    for row in rows:
        arch_id = str(row[0])
        meta_by_arch[arch_id] = (str(row[1]), int(row[2]))
        grouped_weights[arch_id][str(row[3])] = float(row[4]) * float(row[5])

    return tuple(
        _ConsensusProfile(
            archetype_id=arch_id,
            archetype_name=meta_by_arch[arch_id][0],
            archetype_entries=meta_by_arch[arch_id][1],
            card_weights=weights,
        )
        for arch_id, weights in grouped_weights.items()
    )


def _weighted_cosine_similarity(
    deck_counts: dict[str, int],
    consensus_weights: dict[str, float],
) -> float:
    if not deck_counts or not consensus_weights:
        return 0.0
    deck_norm = math.sqrt(sum(float(count * count) for count in deck_counts.values()))
    ref_norm = math.sqrt(sum(weight * weight for weight in consensus_weights.values()))
    if deck_norm <= 0.0 or ref_norm <= 0.0:
        return 0.0
    dot = sum(
        float(count) * consensus_weights[card_id]
        for card_id, count in deck_counts.items()
        if card_id in consensus_weights
    )
    return min(1.0, max(0.0, dot / (deck_norm * ref_norm)))


def _rank_archetype_candidates(
    normalized_cards: tuple[NormalizedDeckCard, ...],
    profiles: tuple[_ConsensusProfile, ...],
    *,
    limit: int = 5,
) -> tuple[ArchetypeMatchCandidate, ...]:
    deck_counts = {card.card_id: card.count for card in normalized_cards}
    scored = [
        ArchetypeMatchCandidate(
            archetype_id=profile.archetype_id,
            archetype_name=profile.archetype_name,
            similarity=_weighted_cosine_similarity(deck_counts, profile.card_weights),
            archetype_entries=profile.archetype_entries,
        )
        for profile in profiles
    ]
    scored.sort(key=lambda item: (-item.similarity, -item.archetype_entries, item.archetype_id))
    return tuple(scored[:limit])


def _determine_confidence(
    supporting_matches: int,
    meta_coverage: float,
    thresholds: DeckDiagnosisThresholds,
) -> DiagnosisConfidence:
    if (
        supporting_matches >= thresholds.high_confidence_matches
        and meta_coverage >= thresholds.high_confidence_coverage
    ):
        return "high"
    if (
        supporting_matches >= thresholds.medium_confidence_matches
        and meta_coverage >= thresholds.medium_confidence_coverage
    ):
        return "medium"
    return "low"


def _compute_calibrated_prediction(
    con: duckdb.DuckDBPyConnection,
    *,
    era_id: str,
    tournament_tier: TournamentTierFilter,
    archetype_id: str,
    prior_strength: float,
    min_matchup_matches: int,
    matchup_result_limit: int,
) -> _CalibratedPrediction:
    slice_clauses = ["format_era_id = ?"]
    slice_params: list[Any] = [era_id]
    if tournament_tier != "all":
        slice_clauses.append("tournament_tier = ?")
        slice_params.append(tournament_tier)
    slice_where = " AND ".join(slice_clauses)

    meta_rows = con.execute(
        f"""
        SELECT
            archetype_id,
            MAX(archetype_name) AS archetype_name,
            CAST(SUM(entries) AS INTEGER) AS entries
        FROM mart_meta_summary
        WHERE {slice_where}
        GROUP BY archetype_id
        HAVING SUM(entries) > 0
        ORDER BY archetype_id ASC
        """,
        slice_params,
    ).fetchall()

    total_slice_entries = sum(int(row[2]) for row in meta_rows)
    opponent_entries: dict[str, tuple[str, int]] = {
        str(row[0]): (str(row[1]), int(row[2]))
        for row in meta_rows
        if str(row[0]) != archetype_id
    }
    total_non_mirror_entries = sum(entries for _name, entries in opponent_entries.values())

    matchup_rows = con.execute(
        f"""
        SELECT
            opponent_archetype_id,
            MAX(opponent_archetype_name) AS opponent_archetype_name,
            CAST(SUM(wins) AS INTEGER) AS wins,
            CAST(SUM(losses) AS INTEGER) AS losses,
            CAST(SUM(draws) AS INTEGER) AS draws,
            CAST(SUM(decisive_matches) AS INTEGER) AS decisive_matches,
            CAST(SUM(total_matches) AS INTEGER) AS total_matches
        FROM mart_matchups
        WHERE {slice_where}
          AND archetype_id = ?
          AND NOT is_mirror
        GROUP BY opponent_archetype_id
        """,
        [*slice_params, archetype_id],
    ).fetchall()

    weighted_sum = 0.0
    covered_entries = 0
    supporting_matches = 0
    summaries: list[CalibratedMatchupSummary] = []

    for row in matchup_rows:
        opp_id = str(row[0])
        opp_meta = opponent_entries.get(opp_id)
        if opp_meta is None:
            continue
        opp_name_meta, opp_entries = opp_meta
        wins = int(row[2])
        losses = int(row[3])
        draws = int(row[4])
        decisive = int(row[5])
        total_matches = int(row[6])
        if decisive < min_matchup_matches or opp_entries <= 0:
            continue

        observed_rate = (wins / decisive) if decisive > 0 else None
        cal_rate = empirical_bayes_win_rate(wins, decisive, prior_strength=prior_strength)
        ci_lo, ci_hi = wilson_ci_95(wins, decisive)
        draw_rate = (draws / total_matches) if total_matches > 0 else None
        opp_share = (opp_entries / total_slice_entries) if total_slice_entries > 0 else 0.0

        weighted_sum += cal_rate * opp_entries
        covered_entries += opp_entries
        supporting_matches += decisive
        summaries.append(
            CalibratedMatchupSummary(
                opponent_archetype_id=opp_id,
                opponent_archetype_name=str(row[1]) or opp_name_meta,
                opponent_meta_share=opp_share,
                wins=wins,
                losses=losses,
                draws=draws,
                decisive_matches=decisive,
                observed_non_mirror_win_rate=observed_rate,
                calibrated_win_rate=cal_rate,
                ci_lower=ci_lo,
                ci_upper=ci_hi,
                draw_rate=draw_rate,
            )
        )

    if covered_entries == 0 or supporting_matches == 0:
        return _CalibratedPrediction(
            calibrated_win_rate=None,
            meta_coverage=0.0,
            supporting_matches=0,
            best_matchups=(),
            worst_matchups=(),
        )

    calibrated_win_rate = weighted_sum / covered_entries
    meta_coverage = (
        covered_entries / total_non_mirror_entries
        if total_non_mirror_entries > 0
        else 0.0
    )
    best = tuple(
        sorted(
            summaries,
            key=lambda item: (
                -item.calibrated_win_rate,
                -item.decisive_matches,
                item.opponent_archetype_id,
            ),
        )[:matchup_result_limit]
    )
    worst = tuple(
        sorted(
            summaries,
            key=lambda item: (
                item.calibrated_win_rate,
                -item.decisive_matches,
                item.opponent_archetype_id,
            ),
        )[:matchup_result_limit]
    )
    return _CalibratedPrediction(
        calibrated_win_rate=calibrated_win_rate,
        meta_coverage=meta_coverage,
        supporting_matches=supporting_matches,
        best_matchups=best,
        worst_matchups=worst,
    )


@dataclass(frozen=True, slots=True)
class _MlDiagnosisOutput:
    available: bool
    win_rate: float | None
    message: str | None
    shap_attributions: tuple[ShapAttribution, ...]
    opponents_evaluated: int
    meta_coverage: float
    model_metadata: MatchupModelMetadata | None


def _empty_ml_output(
    *,
    available: bool,
    message: str,
    model_metadata: MatchupModelMetadata | None = None,
) -> _MlDiagnosisOutput:
    return _MlDiagnosisOutput(
        available=available,
        win_rate=None,
        message=message,
        shap_attributions=(),
        opponents_evaluated=0,
        meta_coverage=0.0,
        model_metadata=model_metadata,
    )


def _materialize_consensus_deck_20(
    ranked_cards: Sequence[tuple[str, float, float, float]],
) -> dict[str, float]:
    """Reconstruct a discrete 20-card deck from Consensus Decklist rows to avoid train-serve skew.

    Each tuple is (card_id, adoption_rate, avg_copies_when_included, avg_copies_overall),
    ordered from highest adoption to lowest.
    """
    deck: dict[str, float] = {}
    remaining = REQUIRED_DECK_SIZE
    for card_id, _adoption, avg_when_included, avg_overall in ranked_cards:
        if remaining <= 0:
            break
        desired = 2 if (avg_overall >= 1.4 or avg_when_included >= 1.6) else 1
        copies = min(MAX_COPIES_PER_CARD_NAME, desired, remaining)
        if copies > 0:
            deck[card_id] = float(copies)
            remaining -= copies
    if remaining > 0:
        for card_id, _adoption, _avg_when_included, _avg_overall in ranked_cards:
            if remaining <= 0:
                break
            current = int(deck.get(card_id, 0.0))
            room = MAX_COPIES_PER_CARD_NAME - current
            if room > 0:
                add = min(room, remaining)
                deck[card_id] = float(current + add)
                remaining -= add
    return deck


def _compute_ml_diagnosis(
    con: duckdb.DuckDBPyConnection,
    *,
    matchup_model: _MatchupPredictorProtocol | None,
    normalized_cards: tuple[NormalizedDeckCard, ...],
    era_id: str | None,
    tournament_tier: TournamentTierFilter,
    top_k_shap: int = 10,
) -> _MlDiagnosisOutput:
    if matchup_model is None:
        return _empty_ml_output(available=False, message=_ML_UNAVAILABLE_MESSAGE)

    metadata = matchup_model.metadata
    if not normalized_cards or era_id is None:
        return _empty_ml_output(
            available=True,
            message=_ML_NO_META_OPPONENTS_MESSAGE,
            model_metadata=metadata,
        )

    slice_clauses = ["format_era_id = ?"]
    slice_params: list[Any] = [era_id]
    if tournament_tier != "all":
        slice_clauses.append("tournament_tier = ?")
        slice_params.append(tournament_tier)
    slice_where = " AND ".join(slice_clauses)

    meta_rows = con.execute(
        f"""
        SELECT
            archetype_id,
            CAST(SUM(entries) AS INTEGER) AS entries
        FROM mart_meta_summary
        WHERE {slice_where}
          AND archetype_id != 'unclassified'
        GROUP BY archetype_id
        HAVING SUM(entries) > 0
        ORDER BY archetype_id ASC
        """,
        slice_params,
    ).fetchall()
    total_entries = sum(int(row[1]) for row in meta_rows)
    if total_entries <= 0:
        return _empty_ml_output(
            available=True,
            message=_ML_NO_META_OPPONENTS_MESSAGE,
            model_metadata=metadata,
        )
    opponent_shares = {str(row[0]): int(row[1]) / total_entries for row in meta_rows}

    consensus_rows = con.execute(
        """
        SELECT
            archetype_id,
            card_id,
            adoption_rate,
            avg_copies_when_included,
            avg_copies_overall
        FROM mart_archetype_consensus
        WHERE format_era_id = ?
        ORDER BY
            archetype_id ASC,
            adoption_rate DESC,
            avg_copies_overall DESC,
            card_id ASC
        """,
        [era_id],
    ).fetchall()
    ranked_opp_cards: dict[str, list[tuple[str, float, float, float]]] = defaultdict(list)
    for row in consensus_rows:
        arch_id = str(row[0])
        if arch_id in opponent_shares:
            ranked_opp_cards[arch_id].append(
                (str(row[1]), float(row[2]), float(row[3]), float(row[4]))
            )

    opponent_decks = {
        arch_id: deck
        for arch_id, cards in ranked_opp_cards.items()
        if (deck := _materialize_consensus_deck_20(cards))
    }

    if not opponent_decks:
        return _empty_ml_output(
            available=True,
            message=_ML_NO_META_OPPONENTS_MESSAGE,
            model_metadata=metadata,
        )

    catalog = load_catalog_card_meta_duckdb(con)
    user_deck_counts = {card.card_id: float(card.count) for card in normalized_cards}
    prediction = matchup_model.predict_against_meta(
        user_deck_counts,
        opponent_decks,
        opponent_shares,
        catalog,
        top_k_shap=top_k_shap,
    )
    if prediction is None:
        return _empty_ml_output(
            available=True,
            message=_ML_NO_META_OPPONENTS_MESSAGE,
            model_metadata=metadata,
        )
    return _MlDiagnosisOutput(
        available=True,
        win_rate=prediction.win_rate,
        message=_ML_LIMITATION_MESSAGE,
        shap_attributions=prediction.shap_attributions,
        opponents_evaluated=prediction.opponents_evaluated,
        meta_coverage=prediction.meta_coverage,
        model_metadata=prediction.model_metadata,
    )


def _unknown_result(
    *,
    format_era_id: str | None,
    era_name: str | None,
    tournament_tier: TournamentTierFilter,
    prior_strength: float,
    validation: DeckValidationResult,
    normalized_cards: tuple[NormalizedDeckCard, ...],
    message: str,
    archetype_id: str | None = None,
    archetype_name: str | None = None,
    similarity: float = 0.0,
    candidates: tuple[ArchetypeMatchCandidate, ...] = (),
    ml: _MlDiagnosisOutput | None = None,
) -> DeckDiagnosisResult:
    effective_ml = ml or _MlDiagnosisOutput(
        available=False,
        win_rate=None,
        message=_ML_UNAVAILABLE_MESSAGE,
        shap_attributions=(),
        opponents_evaluated=0,
        meta_coverage=0.0,
        model_metadata=None,
    )
    return DeckDiagnosisResult(
        format_era_id=format_era_id,
        era_name=era_name,
        tournament_tier=tournament_tier,
        prior_strength=prior_strength,
        validation=validation,
        normalized_cards=normalized_cards,
        archetype_id=archetype_id,
        archetype_name=archetype_name,
        similarity=similarity,
        candidates=candidates,
        calibrated_win_rate=None,
        meta_coverage=0.0,
        supporting_matches=0,
        confidence="unknown",
        message=message,
        best_matchups=(),
        worst_matchups=(),
        ml_available=effective_ml.available,
        ml_win_rate=effective_ml.win_rate,
        ml_message=effective_ml.message,
        ml_shap_attributions=effective_ml.shap_attributions,
        ml_opponents_evaluated=effective_ml.opponents_evaluated,
        ml_meta_coverage=effective_ml.meta_coverage,
        ml_model_metadata=effective_ml.model_metadata,
    )


def deck_diagnosis_options_duckdb(duckdb_path: Path) -> DeckDiagnosisOptions:
    """List available Format Eras and tournament tiers for stateless deck diagnosis."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_diagnosis_tables(con)
        eras, default_era_id = _fetch_diagnosis_eras(con)
    return DeckDiagnosisOptions(
        eras=eras,
        default_format_era_id=default_era_id,
        tiers=VALID_TIERS,
    )


def diagnose_deck_duckdb(
    duckdb_path: Path,
    query: DeckDiagnosisQuery,
    *,
    thresholds: DeckDiagnosisThresholds | None = None,
    matchup_model: _MatchupPredictorProtocol | None = None,
) -> DeckDiagnosisResult:
    """Validate, normalize, classify, and predict a deck against Gold DuckDB."""
    effective_thresholds = thresholds or DeckDiagnosisThresholds()
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_diagnosis_tables(con)
        eras, default_era_id = _fetch_diagnosis_eras(con)
        era_id = _clean_optional_str(query.format_era_id) or default_era_id
        era_name = next((e.era_name for e in eras if e.format_era_id == era_id), None)
        prior = _resolve_prior_strength(con, query.prior_strength)
        by_card_id, by_print_id = _load_catalog_lookup(con)
        validation, normalized_cards = _resolve_and_validate_deck(
            query.cards,
            by_card_id,
            by_print_id,
        )

        if not validation.is_valid and not query.allow_invalid_deck_prediction:
            invalid_ml = (
                _MlDiagnosisOutput(
                    available=True,
                    win_rate=None,
                    message=_ML_INVALID_DECK_MESSAGE,
                    shap_attributions=(),
                    opponents_evaluated=0,
                    meta_coverage=0.0,
                    model_metadata=matchup_model.metadata,
                )
                if matchup_model is not None
                else None
            )
            return _unknown_result(
                format_era_id=era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                prior_strength=prior,
                validation=validation,
                normalized_cards=normalized_cards,
                message=(
                    "牌組未通過 PTCG Pocket 構築規則驗證，"
                    "請先修正違規項目後再進行環境勝率診斷。"
                ),
                ml=invalid_ml,
            )

        ml_output = _compute_ml_diagnosis(
            con,
            matchup_model=matchup_model,
            normalized_cards=normalized_cards,
            era_id=era_id,
            tournament_tier=query.tournament_tier,
        )

        if era_id is None:
            return _unknown_result(
                format_era_id=None,
                era_name=None,
                tournament_tier=query.tournament_tier,
                prior_strength=prior,
                validation=validation,
                normalized_cards=normalized_cards,
                message="目前資料庫中尚無可用的 Format Era 與 Consensus Decklist 資料。",
                ml=ml_output,
            )

        profiles = _load_era_consensus_profiles(con, era_id)
        if not profiles:
            return _unknown_result(
                format_era_id=era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                prior_strength=prior,
                validation=validation,
                normalized_cards=normalized_cards,
                message=(
                    f"Format Era `{era_id}` 尚無可用的 Consensus Decklist 資料，"
                    "無法進行原型分類與查表預測。"
                ),
                ml=ml_output,
            )

        candidates = _rank_archetype_candidates(normalized_cards, profiles)
        best_candidate = candidates[0] if candidates else None
        if (
            best_candidate is None
            or best_candidate.similarity < effective_thresholds.similarity_threshold
        ):
            top_sim = best_candidate.similarity if best_candidate is not None else 0.0
            return _unknown_result(
                format_era_id=era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                prior_strength=prior,
                validation=validation,
                normalized_cards=normalized_cards,
                similarity=top_sim,
                candidates=candidates,
                message=(
                    f"未辨識出對應原型（最高加權相似度 {top_sim * 100:.1f}%，"
                    f"低於門檻 {effective_thresholds.similarity_threshold * 100:.0f}%）；"
                    "屬自製或資料外牌組，無法以原型查表預測。"
                ),
                ml=ml_output,
            )

        prediction = _compute_calibrated_prediction(
            con,
            era_id=era_id,
            tournament_tier=query.tournament_tier,
            archetype_id=best_candidate.archetype_id,
            prior_strength=prior,
            min_matchup_matches=query.min_matchup_matches,
            matchup_result_limit=effective_thresholds.matchup_result_limit,
        )

    if prediction.calibrated_win_rate is None:
        return _unknown_result(
            format_era_id=era_id,
            era_name=era_name,
            tournament_tier=query.tournament_tier,
            prior_strength=prior,
            validation=validation,
            normalized_cards=normalized_cards,
            archetype_id=best_candidate.archetype_id,
            archetype_name=best_candidate.archetype_name,
            similarity=best_candidate.similarity,
            candidates=candidates,
            message=(
                f"已辨識為 {best_candidate.archetype_name}（加權相似度 "
                f"{best_candidate.similarity * 100:.1f}%），但目前篩選條件下的"
                "非鏡像對局樣本不足，無法產出 Empirical Bayes 校準勝率估計。"
            ),
            ml=ml_output,
        )

    confidence = _determine_confidence(
        prediction.supporting_matches,
        prediction.meta_coverage,
        effective_thresholds,
    )
    message: str | None = None
    if confidence == "low":
        message = (
            f"支撐樣本數（{prediction.supporting_matches} 場非鏡像決勝局）或 Meta 涵蓋率"
            f"（{prediction.meta_coverage * 100:.1f}%）偏低，估計結果信心偏低，僅供參考。"
        )
    if not validation.is_valid:
        invalid_note = "注意：目前牌組尚未通過構築規則驗證，以下估計僅供草稿試算參考。"
        message = f"{invalid_note} {message}" if message else invalid_note

    return DeckDiagnosisResult(
        format_era_id=era_id,
        era_name=era_name,
        tournament_tier=query.tournament_tier,
        prior_strength=prior,
        validation=validation,
        normalized_cards=normalized_cards,
        archetype_id=best_candidate.archetype_id,
        archetype_name=best_candidate.archetype_name,
        similarity=best_candidate.similarity,
        candidates=candidates,
        calibrated_win_rate=prediction.calibrated_win_rate,
        meta_coverage=prediction.meta_coverage,
        supporting_matches=prediction.supporting_matches,
        confidence=confidence,
        message=message,
        best_matchups=prediction.best_matchups,
        worst_matchups=prediction.worst_matchups,
        ml_available=ml_output.available,
        ml_win_rate=ml_output.win_rate,
        ml_message=ml_output.message,
        ml_shap_attributions=ml_output.shap_attributions,
        ml_opponents_evaluated=ml_output.opponents_evaluated,
        ml_meta_coverage=ml_output.meta_coverage,
        ml_model_metadata=ml_output.model_metadata,
    )
