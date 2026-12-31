"""Gold DuckDB Meta Overview and Weekly Trends query adapter."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import duckdb

TournamentTierFilter = Literal["all", "Standard", "Major"]
MatchPhaseFilter = Literal["all", "swiss", "top_cut"]

VALID_TIERS: tuple[TournamentTierFilter, ...] = ("all", "Standard", "Major")
VALID_WINDOWS: tuple[int | None, ...] = (None, 7, 14, 30)
VALID_PHASES: tuple[MatchPhaseFilter, ...] = ("all", "swiss", "top_cut")

_REQUIRED_META_TABLES = frozenset({"dim_format_era", "dim_tournament", "mart_meta_summary"})


@dataclass(frozen=True, slots=True)
class MetaQuery:
    """Filter specification for Meta Overview and Weekly Trends queries."""

    format_era_id: str | None = None
    tournament_tier: TournamentTierFilter = "all"
    window_days: int | None = None
    phase: MatchPhaseFilter = "all"
    min_entries: int = 1
    top_n_trends: int = 6

    def __post_init__(self) -> None:
        if self.tournament_tier not in VALID_TIERS:
            raise ValueError(f"tournament_tier must be one of {VALID_TIERS}")
        if self.window_days not in VALID_WINDOWS or isinstance(self.window_days, bool):
            raise ValueError(f"window_days must be one of {VALID_WINDOWS}")
        if self.phase not in VALID_PHASES:
            raise ValueError(f"phase must be one of {VALID_PHASES}")
        if type(self.min_entries) is not int or self.min_entries < 1:
            raise ValueError("min_entries must be a positive integer")
        if type(self.top_n_trends) is not int or self.top_n_trends < 1:
            raise ValueError("top_n_trends must be a positive integer")


@dataclass(frozen=True, slots=True)
class FormatEraOption:
    format_era_id: str
    era_name: str
    era_order: int
    era_start_date: date
    era_end_date: date | None
    is_current_era: bool
    eligible_tournaments: int


@dataclass(frozen=True, slots=True)
class MetaFilterOptions:
    eras: tuple[FormatEraOption, ...]
    default_format_era_id: str | None
    tiers: tuple[TournamentTierFilter, ...]
    windows: tuple[int | None, ...]
    phases: tuple[MatchPhaseFilter, ...]
    latest_tournament_date: date | None


@dataclass(frozen=True, slots=True)
class MetaArchetypeStats:
    archetype_id: str
    archetype_name: str
    entries: int
    meta_share: float
    top_cut_entries: int
    top_cut_rate: float | None
    total_matches: int
    mirror_matches: int
    draws: int
    non_mirror_wins: int
    non_mirror_losses: int
    non_mirror_decisive_matches: int
    non_mirror_win_rate: float | None
    draw_rate: float | None


@dataclass(frozen=True, slots=True)
class MetaOverview:
    format_era_id: str | None
    era_name: str | None
    tournament_tier: TournamentTierFilter
    window_days: int | None
    phase: MatchPhaseFilter
    date_start: date | None
    date_end: date | None
    eligible_tournaments: int
    total_entries: int
    total_matches: int
    archetypes: tuple[MetaArchetypeStats, ...]


@dataclass(frozen=True, slots=True)
class MetaTrendPoint:
    tournament_week: date
    archetype_id: str
    archetype_name: str
    entries: int
    meta_share: float
    total_matches: int
    non_mirror_decisive_matches: int
    non_mirror_win_rate: float | None
    draw_rate: float | None


@dataclass(frozen=True, slots=True)
class MetaTrends:
    format_era_id: str | None
    tournament_tier: TournamentTierFilter
    window_days: int | None
    phase: MatchPhaseFilter
    weeks: tuple[date, ...]
    archetype_ids: tuple[str, ...]
    points: tuple[MetaTrendPoint, ...]


@dataclass(frozen=True, slots=True)
class _PhaseColumns:
    entries: str
    total_matches: str
    mirror_matches: str
    draws: str
    non_mirror_wins: str
    non_mirror_losses: str
    tournament_flag: str | None


@dataclass(frozen=True, slots=True)
class _ResolvedSlice:
    era_id: str | None
    phase_cols: _PhaseColumns
    where_sql: str
    params: list[Any]
    empty_window: bool


_PHASE_COLUMN_MAP: dict[MatchPhaseFilter, _PhaseColumns] = {
    "all": _PhaseColumns(
        entries="entries",
        total_matches="total_matches",
        mirror_matches="mirror_matches",
        draws="draws",
        non_mirror_wins="non_mirror_wins",
        non_mirror_losses="non_mirror_losses",
        tournament_flag=None,
    ),
    "swiss": _PhaseColumns(
        entries="swiss_entries",
        total_matches="swiss_matches",
        mirror_matches="swiss_mirror_matches",
        draws="swiss_draws",
        non_mirror_wins="swiss_non_mirror_wins",
        non_mirror_losses="swiss_non_mirror_losses",
        tournament_flag="has_swiss",
    ),
    "top_cut": _PhaseColumns(
        entries="top_cut_entries",
        total_matches="top_cut_matches",
        mirror_matches="top_cut_mirror_matches",
        draws="top_cut_draws",
        non_mirror_wins="top_cut_non_mirror_wins",
        non_mirror_losses="top_cut_non_mirror_losses",
        tournament_flag="has_top_cut",
    ),
}


def _clean_era(format_era_id: str | None) -> str | None:
    if format_era_id is None:
        return None
    stripped = format_era_id.strip()
    return stripped if stripped else None


def _ensure_meta_tables(con: duckdb.DuckDBPyConnection) -> None:
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        """
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    missing = sorted(_REQUIRED_META_TABLES - existing)
    if missing:
        raise ValueError(f"Gold DuckDB missing required meta tables: {', '.join(missing)}")


def _resolve_era_name(con: duckdb.DuckDBPyConnection, format_era_id: str | None) -> str | None:
    if format_era_id is None:
        return None
    row = con.execute(
        "SELECT era_name FROM dim_format_era WHERE format_era_id = ?",
        [format_era_id],
    ).fetchone()
    return str(row[0]) if row is not None else None


def _resolve_window_bounds(
    con: duckdb.DuckDBPyConnection,
    format_era_id: str | None,
    window_days: int | None,
) -> tuple[date | None, date | None]:
    if window_days is None:
        return None, None
    clauses = ["is_eligible"]
    params: list[Any] = []
    if format_era_id is not None:
        clauses.append("format_era_id = ?")
        params.append(format_era_id)
    row = con.execute(
        f"SELECT MAX(tournament_date) FROM dim_tournament WHERE {' AND '.join(clauses)}",
        params,
    ).fetchone()
    anchor = row[0] if row is not None else None
    if anchor is None:
        return None, None
    return anchor - timedelta(days=window_days - 1), anchor


def _resolve_slice(con: duckdb.DuckDBPyConnection, query: MetaQuery) -> _ResolvedSlice:
    era_id = _clean_era(query.format_era_id)
    phase_cols = _PHASE_COLUMN_MAP[query.phase]
    window_start, window_end = _resolve_window_bounds(con, era_id, query.window_days)
    if query.window_days is not None and window_start is None:
        return _ResolvedSlice(
            era_id=era_id,
            phase_cols=phase_cols,
            where_sql="",
            params=[],
            empty_window=True,
        )

    clauses: list[str] = []
    params: list[Any] = []
    if era_id is not None:
        clauses.append("format_era_id = ?")
        params.append(era_id)
    if query.tournament_tier != "all":
        clauses.append("tournament_tier = ?")
        params.append(query.tournament_tier)
    if window_start is not None and window_end is not None:
        clauses.append("tournament_date >= ?")
        clauses.append("tournament_date <= ?")
        params.extend([window_start, window_end])
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return _ResolvedSlice(
        era_id=era_id,
        phase_cols=phase_cols,
        where_sql=where_sql,
        params=params,
        empty_window=False,
    )


def _safe_rate(numerator: int, denominator: int) -> float | None:
    return (numerator / denominator) if denominator > 0 else None


def meta_filter_options_duckdb(duckdb_path: Path) -> MetaFilterOptions:
    """Fetch Format Era options and dataset freshness directly from Gold DuckDB."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_meta_tables(con)
        era_rows = con.execute(
            """
            SELECT
                e.format_era_id,
                e.era_name,
                e.era_order,
                e.era_start_date,
                e.era_end_date,
                e.is_current_era,
                COUNT(t.tournament_id) AS eligible_tournaments
            FROM dim_format_era AS e
            LEFT JOIN dim_tournament AS t
                ON e.format_era_id = t.format_era_id
                AND t.is_eligible
            GROUP BY
                e.format_era_id,
                e.era_name,
                e.era_order,
                e.era_start_date,
                e.era_end_date,
                e.is_current_era
            ORDER BY e.era_order ASC
            """
        ).fetchall()
        latest_row = con.execute(
            "SELECT MAX(tournament_date) FROM dim_tournament WHERE is_eligible"
        ).fetchone()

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

    eras_with_data = [era for era in eras if era.eligible_tournaments > 0]
    default_era_id: str | None
    if eras_with_data:
        default_era_id = eras_with_data[-1].format_era_id
    elif eras:
        default_era_id = eras[-1].format_era_id
    else:
        default_era_id = None

    latest_date = latest_row[0] if latest_row is not None else None
    return MetaFilterOptions(
        eras=eras,
        default_format_era_id=default_era_id,
        tiers=VALID_TIERS,
        windows=VALID_WINDOWS,
        phases=VALID_PHASES,
        latest_tournament_date=latest_date,
    )


def meta_overview_duckdb(duckdb_path: Path, query: MetaQuery) -> MetaOverview:
    """Aggregate Eligible Tournament Meta Overview metrics for the requested slice."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_meta_tables(con)
        resolved = _resolve_slice(con, query)
        era_name = _resolve_era_name(con, resolved.era_id)
        if resolved.empty_window:
            return MetaOverview(
                format_era_id=resolved.era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                window_days=query.window_days,
                phase=query.phase,
                date_start=None,
                date_end=None,
                eligible_tournaments=0,
                total_entries=0,
                total_matches=0,
                archetypes=(),
            )

        cols = resolved.phase_cols
        t_clauses = ["is_eligible"]
        if cols.tournament_flag is not None:
            t_clauses.append(cols.tournament_flag)
        if resolved.where_sql:
            t_where = (
                f"WHERE {' AND '.join(t_clauses)} "
                f"AND {resolved.where_sql.removeprefix('WHERE ')}"
            )
        else:
            t_where = f"WHERE {' AND '.join(t_clauses)}"

        t_summary = con.execute(
            f"""
            SELECT
                COUNT(DISTINCT tournament_id) AS eligible_tournaments,
                MIN(tournament_date) AS date_start,
                MAX(tournament_date) AS date_end
            FROM dim_tournament
            {t_where}
            """,
            resolved.params,
        ).fetchone()

        rows = con.execute(
            f"""
            SELECT
                archetype_id,
                MAX(archetype_name) AS archetype_name,
                CAST(SUM(top_cut_field_entries) AS INTEGER) AS top_cut_field_entries,
                CAST(SUM({cols.entries}) AS INTEGER) AS slice_entries,
                CAST(SUM(top_cut_entries) AS INTEGER) AS top_cut_entries,
                CAST(SUM({cols.total_matches}) AS INTEGER) AS total_matches,
                CAST(SUM({cols.mirror_matches}) AS INTEGER) AS mirror_matches,
                CAST(SUM({cols.draws}) AS INTEGER) AS draws,
                CAST(SUM({cols.non_mirror_wins}) AS INTEGER) AS non_mirror_wins,
                CAST(SUM({cols.non_mirror_losses}) AS INTEGER) AS non_mirror_losses
            FROM mart_meta_summary
            {resolved.where_sql}
            GROUP BY archetype_id
            HAVING SUM({cols.entries}) > 0
            ORDER BY slice_entries DESC, total_matches DESC, archetype_id ASC
            """,
            resolved.params,
        ).fetchall()

    eligible_tournaments = int(t_summary[0]) if t_summary is not None else 0
    date_start = t_summary[1] if t_summary is not None else None
    date_end = t_summary[2] if t_summary is not None else None

    if not rows or eligible_tournaments == 0:
        return MetaOverview(
            format_era_id=resolved.era_id,
            era_name=era_name,
            tournament_tier=query.tournament_tier,
            window_days=query.window_days,
            phase=query.phase,
            date_start=None,
            date_end=None,
            eligible_tournaments=0,
            total_entries=0,
            total_matches=0,
            archetypes=(),
        )

    total_entries = sum(int(row[3]) for row in rows)
    total_matches = sum(int(row[5]) for row in rows) // 2

    archetypes: list[MetaArchetypeStats] = []
    for row in rows:
        top_cut_field_entries = int(row[2])
        slice_entries = int(row[3])
        if slice_entries < query.min_entries:
            continue
        top_cut_entries = int(row[4])
        arch_matches = int(row[5])
        mirror_matches = int(row[6])
        draws = int(row[7])
        nm_wins = int(row[8])
        nm_losses = int(row[9])
        nm_decisive = nm_wins + nm_losses
        archetypes.append(
            MetaArchetypeStats(
                archetype_id=str(row[0]),
                archetype_name=str(row[1]),
                entries=slice_entries,
                meta_share=(slice_entries / total_entries) if total_entries > 0 else 0.0,
                top_cut_entries=top_cut_entries,
                top_cut_rate=_safe_rate(top_cut_entries, top_cut_field_entries),
                total_matches=arch_matches,
                mirror_matches=mirror_matches,
                draws=draws,
                non_mirror_wins=nm_wins,
                non_mirror_losses=nm_losses,
                non_mirror_decisive_matches=nm_decisive,
                non_mirror_win_rate=_safe_rate(nm_wins, nm_decisive),
                draw_rate=_safe_rate(draws, arch_matches),
            )
        )

    return MetaOverview(
        format_era_id=resolved.era_id,
        era_name=era_name,
        tournament_tier=query.tournament_tier,
        window_days=query.window_days,
        phase=query.phase,
        date_start=date_start,
        date_end=date_end,
        eligible_tournaments=eligible_tournaments,
        total_entries=total_entries,
        total_matches=total_matches,
        archetypes=tuple(archetypes),
    )


def meta_trends_duckdb(
    duckdb_path: Path,
    query: MetaQuery,
    *,
    archetype_ids: Sequence[str] | None = None,
) -> MetaTrends:
    """Compute weekly Meta share and Non-Mirror Win Rate trends for top or chosen Archetypes."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_meta_tables(con)
        resolved = _resolve_slice(con, query)
        if resolved.empty_window:
            return MetaTrends(
                format_era_id=resolved.era_id,
                tournament_tier=query.tournament_tier,
                window_days=query.window_days,
                phase=query.phase,
                weeks=(),
                archetype_ids=(),
                points=(),
            )

        cols = resolved.phase_cols
        weekly_totals_rows = con.execute(
            f"""
            SELECT
                tournament_week,
                CAST(SUM({cols.entries}) AS INTEGER) AS week_total_entries
            FROM mart_meta_summary
            {resolved.where_sql}
            GROUP BY tournament_week
            HAVING SUM({cols.entries}) > 0
            ORDER BY tournament_week ASC
            """,
            resolved.params,
        ).fetchall()

        if not weekly_totals_rows:
            return MetaTrends(
                format_era_id=resolved.era_id,
                tournament_tier=query.tournament_tier,
                window_days=query.window_days,
                phase=query.phase,
                weeks=(),
                archetype_ids=(),
                points=(),
            )

        weekly_totals = {row[0]: int(row[1]) for row in weekly_totals_rows}
        weeks = tuple(row[0] for row in weekly_totals_rows)

        if archetype_ids is not None:
            selected_ids = tuple(dict.fromkeys(aid.strip() for aid in archetype_ids if aid.strip()))
        else:
            top_rows = con.execute(
                f"""
                SELECT archetype_id
                FROM mart_meta_summary
                {resolved.where_sql}
                GROUP BY archetype_id
                HAVING SUM({cols.entries}) >= ?
                ORDER BY SUM({cols.entries}) DESC, SUM({cols.total_matches}) DESC, archetype_id ASC
                LIMIT ?
                """,
                [*resolved.params, query.min_entries, query.top_n_trends],
            ).fetchall()
            selected_ids = tuple(str(row[0]) for row in top_rows)

        if not selected_ids:
            return MetaTrends(
                format_era_id=resolved.era_id,
                tournament_tier=query.tournament_tier,
                window_days=query.window_days,
                phase=query.phase,
                weeks=weeks,
                archetype_ids=(),
                points=(),
            )

        placeholders = ", ".join("?" for _ in selected_ids)
        arch_filter = f"archetype_id IN ({placeholders})"
        full_where = (
            f"{resolved.where_sql} AND {arch_filter}"
            if resolved.where_sql
            else f"WHERE {arch_filter}"
        )

        point_rows = con.execute(
            f"""
            SELECT
                tournament_week,
                archetype_id,
                MAX(archetype_name) AS archetype_name,
                CAST(SUM({cols.entries}) AS INTEGER) AS entries,
                CAST(SUM({cols.total_matches}) AS INTEGER) AS total_matches,
                CAST(SUM({cols.draws}) AS INTEGER) AS draws,
                CAST(SUM({cols.non_mirror_wins}) AS INTEGER) AS non_mirror_wins,
                CAST(SUM({cols.non_mirror_losses}) AS INTEGER) AS non_mirror_losses
            FROM mart_meta_summary
            {full_where}
            GROUP BY tournament_week, archetype_id
            HAVING SUM({cols.entries}) > 0
            ORDER BY tournament_week ASC, entries DESC, archetype_id ASC
            """,
            [*resolved.params, *selected_ids],
        ).fetchall()

    points: list[MetaTrendPoint] = []
    for row in point_rows:
        week = row[0]
        entries = int(row[3])
        week_total = weekly_totals.get(week, 0)
        total_matches = int(row[4])
        draws = int(row[5])
        nm_wins = int(row[6])
        nm_losses = int(row[7])
        nm_decisive = nm_wins + nm_losses
        points.append(
            MetaTrendPoint(
                tournament_week=week,
                archetype_id=str(row[1]),
                archetype_name=str(row[2]),
                entries=entries,
                meta_share=(entries / week_total) if week_total > 0 else 0.0,
                total_matches=total_matches,
                non_mirror_decisive_matches=nm_decisive,
                non_mirror_win_rate=_safe_rate(nm_wins, nm_decisive),
                draw_rate=_safe_rate(draws, total_matches),
            )
        )

    return MetaTrends(
        format_era_id=resolved.era_id,
        tournament_tier=query.tournament_tier,
        window_days=query.window_days,
        phase=query.phase,
        weeks=weeks,
        archetype_ids=selected_ids,
        points=tuple(points),
    )
