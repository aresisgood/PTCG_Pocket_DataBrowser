"""Gold DuckDB Archetype Deep-Dive (Consensus Decklist & Tech Card Lift) query adapter."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import duckdb

from .meta_overview import FormatEraOption

CardRole = Literal["core", "flex", "tech"]

_REQUIRED_DEEP_DIVE_TABLES = frozenset(
    {
        "dim_format_era",
        "dim_tournament",
        "mart_meta_summary",
        "mart_archetype_consensus",
        "mart_card_lift",
    }
)


@dataclass(frozen=True, slots=True)
class ArchetypeDetailQuery:
    """Filter specification for Archetype Deep-Dive queries."""

    archetype_id: str
    format_era_id: str | None = None
    min_group_entries: int = 1
    min_group_matches: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.archetype_id, str) or not self.archetype_id.strip():
            raise ValueError("archetype_id must be a non-empty string")
        if type(self.min_group_entries) is not int or self.min_group_entries < 1:
            raise ValueError("min_group_entries must be a positive integer")
        if type(self.min_group_matches) is not int or self.min_group_matches < 0:
            raise ValueError("min_group_matches must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class ArchetypeOption:
    format_era_id: str | None
    era_name: str | None
    archetype_id: str
    archetype_name: str
    decklist_entries: int
    total_entries: int
    meta_share: float | None
    non_mirror_win_rate: float | None
    top_cut_rate: float | None


@dataclass(frozen=True, slots=True)
class ArchetypeDeepDiveOptions:
    eras: tuple[FormatEraOption, ...]
    default_format_era_id: str | None
    selected_format_era_id: str | None
    archetypes: tuple[ArchetypeOption, ...]


@dataclass(frozen=True, slots=True)
class ConsensusCard:
    card_id: str
    card_name: str
    card_type: str
    trainer_type: str
    element: str
    canonical_print_id: str
    canonical_image_url: str
    archetype_entries: int
    entries_with_card: int
    total_copies: int
    adoption_rate: float
    avg_copies_when_included: float
    avg_copies_overall: float
    card_role: CardRole


@dataclass(frozen=True, slots=True)
class CardLiftRecord:
    card_id: str
    card_name: str
    card_type: str
    canonical_print_id: str
    adoption_rate: float
    avg_copies_when_included: float
    with_entries: int
    without_entries: int
    with_non_mirror_wins: int
    with_non_mirror_losses: int
    with_non_mirror_decisive_matches: int
    without_non_mirror_wins: int
    without_non_mirror_losses: int
    without_non_mirror_decisive_matches: int
    with_non_mirror_win_rate: float | None
    with_win_rate_ci_lower: float | None
    with_win_rate_ci_upper: float | None
    without_non_mirror_win_rate: float | None
    without_win_rate_ci_lower: float | None
    without_win_rate_ci_upper: float | None
    win_rate_lift: float | None
    win_rate_lift_ci_lower: float | None
    win_rate_lift_ci_upper: float | None
    eb_win_rate_lift: float | None
    is_win_rate_lift_significant: bool
    with_top_cut_field_entries: int
    with_top_cut_entries: int
    without_top_cut_field_entries: int
    without_top_cut_entries: int
    with_top_cut_rate: float | None
    without_top_cut_rate: float | None
    top_cut_rate_lift: float | None
    top_cut_lift_ci_lower: float | None
    top_cut_lift_ci_upper: float | None
    is_top_cut_lift_significant: bool


@dataclass(frozen=True, slots=True)
class ArchetypeDetail:
    format_era_id: str | None
    era_name: str | None
    archetype_id: str
    archetype_name: str
    decklist_entries: int
    total_entries: int
    meta_share: float | None
    non_mirror_wins: int
    non_mirror_losses: int
    non_mirror_decisive_matches: int
    non_mirror_win_rate: float | None
    draw_rate: float | None
    top_cut_entries: int
    top_cut_rate: float | None
    consensus_cards: tuple[ConsensusCard, ...]
    card_lifts: tuple[CardLiftRecord, ...]
    excluded_low_sample_lifts: int


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _opt_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _safe_rate(numerator: int, denominator: int) -> float | None:
    return (numerator / denominator) if denominator > 0 else None


def _parse_card_role(value: Any) -> CardRole:
    role = str(value)
    if role == "core":
        return "core"
    if role == "flex":
        return "flex"
    if role == "tech":
        return "tech"
    raise ValueError(f"unexpected card_role value: {role!r}")


def _ensure_deep_dive_tables(con: duckdb.DuckDBPyConnection) -> None:
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        """
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    missing = sorted(_REQUIRED_DEEP_DIVE_TABLES - existing)
    if missing:
        raise ValueError(
            f"Gold DuckDB missing required archetype deep-dive tables: {', '.join(missing)}"
        )


def _fetch_eras_and_default(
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
    default_era_id: str | None
    if eras_with_consensus:
        default_era_id = eras_with_consensus[-1]
    elif eras:
        default_era_id = eras[-1].format_era_id
    else:
        default_era_id = None
    return eras, default_era_id


def archetype_deep_dive_options_duckdb(
    duckdb_path: Path,
    *,
    format_era_id: str | None = None,
) -> ArchetypeDeepDiveOptions:
    """List Format Eras and available Archetypes with Consensus Decklists."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_deep_dive_tables(con)
        eras, default_era_id = _fetch_eras_and_default(con)
        selected_era_id = _clean_optional_str(format_era_id) or default_era_id

        if selected_era_id is None:
            return ArchetypeDeepDiveOptions(
                eras=eras,
                default_format_era_id=default_era_id,
                selected_format_era_id=None,
                archetypes=(),
            )

        rows = con.execute(
            """
            WITH consensus_archs AS (
                SELECT
                    format_era_id,
                    MAX(era_name) AS era_name,
                    archetype_id,
                    MAX(archetype_name) AS archetype_name,
                    MAX(archetype_entries) AS decklist_entries
                FROM mart_archetype_consensus
                WHERE format_era_id = ?
                GROUP BY format_era_id, archetype_id
            ),
            meta_era_total AS (
                SELECT CAST(COALESCE(SUM(entries), 0) AS INTEGER) AS era_entries
                FROM mart_meta_summary
                WHERE format_era_id = ?
            ),
            meta_arch AS (
                SELECT
                    archetype_id,
                    CAST(SUM(entries) AS INTEGER) AS total_entries,
                    CAST(SUM(non_mirror_wins) AS INTEGER) AS non_mirror_wins,
                    CAST(SUM(non_mirror_losses) AS INTEGER) AS non_mirror_losses,
                    CAST(SUM(top_cut_entries) AS INTEGER) AS top_cut_entries,
                    CAST(SUM(top_cut_field_entries) AS INTEGER) AS top_cut_field_entries
                FROM mart_meta_summary
                WHERE format_era_id = ?
                GROUP BY archetype_id
            )
            SELECT
                c.format_era_id,
                c.era_name,
                c.archetype_id,
                c.archetype_name,
                c.decklist_entries,
                COALESCE(m.total_entries, c.decklist_entries) AS total_entries,
                t.era_entries,
                COALESCE(m.non_mirror_wins, 0) AS non_mirror_wins,
                COALESCE(m.non_mirror_losses, 0) AS non_mirror_losses,
                COALESCE(m.top_cut_entries, 0) AS top_cut_entries,
                COALESCE(m.top_cut_field_entries, 0) AS top_cut_field_entries
            FROM consensus_archs AS c
            CROSS JOIN meta_era_total AS t
            LEFT JOIN meta_arch AS m
                ON c.archetype_id = m.archetype_id
            ORDER BY c.decklist_entries DESC, total_entries DESC, c.archetype_id ASC
            """,
            [selected_era_id, selected_era_id, selected_era_id],
        ).fetchall()

    archetypes = tuple(
        ArchetypeOption(
            format_era_id=str(row[0]) if row[0] is not None else None,
            era_name=str(row[1]) if row[1] is not None else None,
            archetype_id=str(row[2]),
            archetype_name=str(row[3]),
            decklist_entries=int(row[4]),
            total_entries=int(row[5]),
            meta_share=_safe_rate(int(row[5]), int(row[6])),
            non_mirror_win_rate=_safe_rate(int(row[7]), int(row[7]) + int(row[8])),
            top_cut_rate=_safe_rate(int(row[9]), int(row[10])),
        )
        for row in rows
    )

    return ArchetypeDeepDiveOptions(
        eras=eras,
        default_format_era_id=default_era_id,
        selected_format_era_id=selected_era_id,
        archetypes=archetypes,
    )


def archetype_detail_duckdb(
    duckdb_path: Path,
    query: ArchetypeDetailQuery,
) -> ArchetypeDetail | None:
    """Fetch Consensus Decklist and Tech Card Lift details for an Archetype in a Format Era."""
    archetype_id = query.archetype_id.strip()

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_deep_dive_tables(con)
        era_id = _clean_optional_str(query.format_era_id)
        if era_id is None:
            _, era_id = _fetch_eras_and_default(con)
        if era_id is None:
            return None

        consensus_rows = con.execute(
            """
            SELECT
                format_era_id,
                era_name,
                archetype_id,
                archetype_name,
                card_id,
                card_name,
                card_type,
                trainer_type,
                element,
                canonical_print_id,
                canonical_image_url,
                archetype_entries,
                entries_with_card,
                total_copies,
                adoption_rate,
                avg_copies_when_included,
                avg_copies_overall,
                card_role
            FROM mart_archetype_consensus
            WHERE format_era_id = ?
              AND archetype_id = ?
            ORDER BY adoption_rate DESC, avg_copies_when_included DESC, card_name ASC
            """,
            [era_id, archetype_id],
        ).fetchall()

        if not consensus_rows:
            return None

        meta_row = con.execute(
            """
            WITH era_total AS (
                SELECT CAST(COALESCE(SUM(entries), 0) AS INTEGER) AS era_entries
                FROM mart_meta_summary
                WHERE format_era_id = ?
            )
            SELECT
                CAST(COALESCE(SUM(m.entries), 0) AS INTEGER) AS total_entries,
                MAX(t.era_entries) AS era_entries,
                CAST(COALESCE(SUM(m.non_mirror_wins), 0) AS INTEGER) AS non_mirror_wins,
                CAST(COALESCE(SUM(m.non_mirror_losses), 0) AS INTEGER) AS non_mirror_losses,
                CAST(COALESCE(SUM(m.draws), 0) AS INTEGER) AS draws,
                CAST(COALESCE(SUM(m.total_matches), 0) AS INTEGER) AS total_matches,
                CAST(COALESCE(SUM(m.top_cut_entries), 0) AS INTEGER) AS top_cut_entries,
                CAST(COALESCE(SUM(m.top_cut_field_entries), 0) AS INTEGER) AS top_cut_field_entries
            FROM mart_meta_summary AS m
            CROSS JOIN era_total AS t
            WHERE m.format_era_id = ?
              AND m.archetype_id = ?
            """,
            [era_id, era_id, archetype_id],
        ).fetchone()

        lift_rows = con.execute(
            """
            SELECT
                card_id,
                card_name,
                card_type,
                canonical_print_id,
                adoption_rate,
                avg_copies_when_included,
                with_entries,
                without_entries,
                with_non_mirror_wins,
                with_non_mirror_losses,
                with_non_mirror_decisive_matches,
                without_non_mirror_wins,
                without_non_mirror_losses,
                without_non_mirror_decisive_matches,
                with_non_mirror_win_rate,
                with_win_rate_ci_lower,
                with_win_rate_ci_upper,
                without_non_mirror_win_rate,
                without_win_rate_ci_lower,
                without_win_rate_ci_upper,
                win_rate_lift,
                win_rate_lift_ci_lower,
                win_rate_lift_ci_upper,
                eb_win_rate_lift,
                is_win_rate_lift_significant,
                with_top_cut_field_entries,
                with_top_cut_entries,
                without_top_cut_field_entries,
                without_top_cut_entries,
                with_top_cut_rate,
                without_top_cut_rate,
                top_cut_rate_lift,
                top_cut_lift_ci_lower,
                top_cut_lift_ci_upper,
                is_top_cut_lift_significant
            FROM mart_card_lift
            WHERE format_era_id = ?
              AND archetype_id = ?
            ORDER BY eb_win_rate_lift DESC NULLS LAST, win_rate_lift DESC NULLS LAST, card_name ASC
            """,
            [era_id, archetype_id],
        ).fetchall()

    first = consensus_rows[0]
    decklist_entries = int(first[11])
    total_entries = int(meta_row[0]) if meta_row and meta_row[0] else decklist_entries
    era_entries = int(meta_row[1]) if meta_row and meta_row[1] else 0
    nm_wins = int(meta_row[2]) if meta_row else 0
    nm_losses = int(meta_row[3]) if meta_row else 0
    draws = int(meta_row[4]) if meta_row else 0
    total_matches = int(meta_row[5]) if meta_row else 0
    top_cut_entries = int(meta_row[6]) if meta_row else 0
    top_cut_field_entries = int(meta_row[7]) if meta_row else 0
    nm_decisive = nm_wins + nm_losses

    consensus_cards = tuple(
        ConsensusCard(
            card_id=str(row[4]),
            card_name=str(row[5]),
            card_type=str(row[6]),
            trainer_type=str(row[7] or ""),
            element=str(row[8] or ""),
            canonical_print_id=str(row[9]),
            canonical_image_url=str(row[10] or ""),
            archetype_entries=int(row[11]),
            entries_with_card=int(row[12]),
            total_copies=int(row[13]),
            adoption_rate=float(row[14]),
            avg_copies_when_included=float(row[15]),
            avg_copies_overall=float(row[16]),
            card_role=_parse_card_role(row[17]),
        )
        for row in consensus_rows
    )

    kept_lifts: list[CardLiftRecord] = []
    excluded_low_sample = 0
    for row in lift_rows:
        record = CardLiftRecord(
            card_id=str(row[0]),
            card_name=str(row[1]),
            card_type=str(row[2]),
            canonical_print_id=str(row[3]),
            adoption_rate=float(row[4]),
            avg_copies_when_included=float(row[5]),
            with_entries=int(row[6]),
            without_entries=int(row[7]),
            with_non_mirror_wins=int(row[8]),
            with_non_mirror_losses=int(row[9]),
            with_non_mirror_decisive_matches=int(row[10]),
            without_non_mirror_wins=int(row[11]),
            without_non_mirror_losses=int(row[12]),
            without_non_mirror_decisive_matches=int(row[13]),
            with_non_mirror_win_rate=_opt_float(row[14]),
            with_win_rate_ci_lower=_opt_float(row[15]),
            with_win_rate_ci_upper=_opt_float(row[16]),
            without_non_mirror_win_rate=_opt_float(row[17]),
            without_win_rate_ci_lower=_opt_float(row[18]),
            without_win_rate_ci_upper=_opt_float(row[19]),
            win_rate_lift=_opt_float(row[20]),
            win_rate_lift_ci_lower=_opt_float(row[21]),
            win_rate_lift_ci_upper=_opt_float(row[22]),
            eb_win_rate_lift=_opt_float(row[23]),
            is_win_rate_lift_significant=bool(row[24]),
            with_top_cut_field_entries=int(row[25]),
            with_top_cut_entries=int(row[26]),
            without_top_cut_field_entries=int(row[27]),
            without_top_cut_entries=int(row[28]),
            with_top_cut_rate=_opt_float(row[29]),
            without_top_cut_rate=_opt_float(row[30]),
            top_cut_rate_lift=_opt_float(row[31]),
            top_cut_lift_ci_lower=_opt_float(row[32]),
            top_cut_lift_ci_upper=_opt_float(row[33]),
            is_top_cut_lift_significant=bool(row[34]),
        )
        if (
            record.with_entries >= query.min_group_entries
            and record.without_entries >= query.min_group_entries
            and record.with_non_mirror_decisive_matches >= query.min_group_matches
            and record.without_non_mirror_decisive_matches >= query.min_group_matches
        ):
            kept_lifts.append(record)
        else:
            excluded_low_sample += 1

    return ArchetypeDetail(
        format_era_id=str(first[0]) if first[0] is not None else None,
        era_name=str(first[1]) if first[1] is not None else None,
        archetype_id=str(first[2]),
        archetype_name=str(first[3]),
        decklist_entries=decklist_entries,
        total_entries=total_entries,
        meta_share=_safe_rate(total_entries, era_entries),
        non_mirror_wins=nm_wins,
        non_mirror_losses=nm_losses,
        non_mirror_decisive_matches=nm_decisive,
        non_mirror_win_rate=_safe_rate(nm_wins, nm_decisive),
        draw_rate=_safe_rate(draws, total_matches),
        top_cut_entries=top_cut_entries,
        top_cut_rate=_safe_rate(top_cut_entries, top_cut_field_entries),
        consensus_cards=consensus_cards,
        card_lifts=tuple(kept_lifts),
        excluded_low_sample_lifts=excluded_low_sample,
    )
