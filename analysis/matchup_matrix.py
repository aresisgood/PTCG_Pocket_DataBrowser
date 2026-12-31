"""Gold DuckDB calibrated Archetype matchup matrix query adapter (ADR-0004)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from .meta_overview import VALID_TIERS, TournamentTierFilter

DEFAULT_MATCHUP_PRIOR_STRENGTH: float = 6.0
WILSON_Z_95: float = 1.959963984540054
MAX_WILSON_COMPATIBLE_PRIOR_STRENGTH: float = 2.0 * WILSON_Z_95 * WILSON_Z_95

_REQUIRED_MATCHUP_TABLES = frozenset(
    {"dim_format_era", "dim_tournament", "mart_meta_summary", "mart_matchups"}
)


def _validate_prior_strength(prior_strength: float) -> float:
    if (
        isinstance(prior_strength, bool)
        or not isinstance(prior_strength, (int, float))
        or not math.isfinite(prior_strength)
        or prior_strength <= 0
        or prior_strength > MAX_WILSON_COMPATIBLE_PRIOR_STRENGTH
    ):
        raise ValueError(
            "prior_strength must be in "
            f"(0, {MAX_WILSON_COMPATIBLE_PRIOR_STRENGTH:.4f}] "
            "so Empirical Bayes remains within Wilson 95% CI"
        )
    return float(prior_strength)


def empirical_bayes_win_rate(
    wins: int,
    decisive_matches: int,
    *,
    prior_strength: float = DEFAULT_MATCHUP_PRIOR_STRENGTH,
) -> float:
    """Compute Beta-Binomial Empirical Bayes win rate smoothed toward a 50% symmetric prior."""
    if decisive_matches < 0 or not 0 <= wins <= decisive_matches:
        raise ValueError("wins must satisfy 0 <= wins <= decisive_matches")
    if isinstance(prior_strength, bool) or not math.isfinite(prior_strength) or prior_strength <= 0:
        raise ValueError("prior_strength must be a positive finite number")
    return (wins + 0.5 * prior_strength) / (decisive_matches + prior_strength)


def wilson_ci_95(wins: int, decisive_matches: int) -> tuple[float, float]:
    """Compute the two-sided 95% Wilson score confidence interval for wins / decisive_matches."""
    if decisive_matches < 0 or not 0 <= wins <= decisive_matches:
        raise ValueError("wins must satisfy 0 <= wins <= decisive_matches")
    if decisive_matches == 0:
        return (0.0, 1.0)
    p = wins / decisive_matches
    z = WILSON_Z_95
    z2 = z * z
    denom = 1.0 + z2 / decisive_matches
    center = (p + z2 / (2.0 * decisive_matches)) / denom
    variance = (p * (1.0 - p) + z2 / (4.0 * decisive_matches)) / decisive_matches
    half = (z * math.sqrt(variance)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


@dataclass(frozen=True, slots=True)
class MatchupMatrixQuery:
    """Filter specification for calibrated Archetype matchup matrix queries."""

    format_era_id: str | None = None
    tournament_tier: TournamentTierFilter = "all"
    top_n: int = 10
    prior_strength: float | None = None

    def __post_init__(self) -> None:
        if self.tournament_tier not in VALID_TIERS:
            raise ValueError(f"tournament_tier must be one of {VALID_TIERS}")
        if type(self.top_n) is not int or self.top_n < 1:
            raise ValueError("top_n must be a positive integer")
        if self.prior_strength is not None:
            _validate_prior_strength(self.prior_strength)


@dataclass(frozen=True, slots=True)
class MatchupMatrixArchetype:
    archetype_id: str
    archetype_name: str
    entries: int
    meta_share: float


@dataclass(frozen=True, slots=True)
class MatchupMatrixCell:
    archetype_id: str
    archetype_name: str
    opponent_archetype_id: str
    opponent_archetype_name: str
    is_mirror: bool
    wins: int
    losses: int
    draws: int
    decisive_matches: int
    mirror_matches: int
    total_matches: int
    raw_win_rate: float | None
    calibrated_win_rate: float | None
    ci_lower: float | None
    ci_upper: float | None
    draw_rate: float | None


@dataclass(frozen=True, slots=True)
class MatchupMatrix:
    format_era_id: str | None
    era_name: str | None
    tournament_tier: TournamentTierFilter
    top_n: int
    prior_strength: float
    eligible_tournaments: int
    total_matches: int
    archetypes: tuple[MatchupMatrixArchetype, ...]
    cells: tuple[tuple[MatchupMatrixCell, ...], ...]

    def cell_for(
        self,
        archetype_id: str,
        opponent_archetype_id: str,
    ) -> MatchupMatrixCell | None:
        """Look up a specific (archetype_id, opponent_archetype_id) cell in the matrix."""
        index = {arch.archetype_id: idx for idx, arch in enumerate(self.archetypes)}
        row_idx = index.get(archetype_id)
        col_idx = index.get(opponent_archetype_id)
        if row_idx is None or col_idx is None:
            return None
        return self.cells[row_idx][col_idx]


@dataclass(frozen=True, slots=True)
class _PairCounts:
    is_mirror: bool
    wins: int
    losses: int
    draws: int
    decisive_matches: int
    mirror_matches: int
    total_matches: int


def _clean_era(format_era_id: str | None) -> str | None:
    if format_era_id is None:
        return None
    stripped = format_era_id.strip()
    return stripped if stripped else None


def _ensure_matchup_tables(con: duckdb.DuckDBPyConnection) -> None:
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        """
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    missing = sorted(_REQUIRED_MATCHUP_TABLES - existing)
    if missing:
        raise ValueError(f"Gold DuckDB missing required matchup tables: {', '.join(missing)}")


def _resolve_era_name(con: duckdb.DuckDBPyConnection, format_era_id: str | None) -> str | None:
    if format_era_id is None:
        return None
    row = con.execute(
        "SELECT era_name FROM dim_format_era WHERE format_era_id = ?",
        [format_era_id],
    ).fetchone()
    return str(row[0]) if row is not None else None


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


def _slice_clauses(
    era_id: str | None,
    tournament_tier: TournamentTierFilter,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if era_id is not None:
        clauses.append("format_era_id = ?")
        params.append(era_id)
    if tournament_tier != "all":
        clauses.append("tournament_tier = ?")
        params.append(tournament_tier)
    return clauses, params


def matchup_matrix_duckdb(duckdb_path: Path, query: MatchupMatrixQuery) -> MatchupMatrix:
    """Query Top N Archetype calibrated matchup matrix directly from Gold DuckDB."""
    era_id = _clean_era(query.format_era_id)
    base_clauses, base_params = _slice_clauses(era_id, query.tournament_tier)
    base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        _ensure_matchup_tables(con)
        era_name = _resolve_era_name(con, era_id)
        prior = _resolve_prior_strength(con, query.prior_strength)

        t_clauses = ["is_eligible", *base_clauses]
        t_row = con.execute(
            f"""
            SELECT COUNT(DISTINCT tournament_id)
            FROM dim_tournament
            WHERE {' AND '.join(t_clauses)}
            """,
            base_params,
        ).fetchone()
        eligible_tournaments = int(t_row[0]) if t_row is not None else 0

        if eligible_tournaments == 0:
            return MatchupMatrix(
                format_era_id=era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                top_n=query.top_n,
                prior_strength=prior,
                eligible_tournaments=0,
                total_matches=0,
                archetypes=(),
                cells=(),
            )

        total_entries_row = con.execute(
            f"""
            SELECT COALESCE(CAST(SUM(entries) AS INTEGER), 0)
            FROM mart_meta_summary
            {base_where}
            """,
            base_params,
        ).fetchone()
        total_slice_entries = int(total_entries_row[0]) if total_entries_row is not None else 0

        arch_clauses = [*base_clauses, "archetype_id != 'unclassified'"]
        arch_rows = con.execute(
            f"""
            SELECT
                archetype_id,
                MAX(archetype_name) AS archetype_name,
                CAST(SUM(entries) AS INTEGER) AS entries,
                CAST(SUM(total_matches) AS INTEGER) AS total_matches
            FROM mart_meta_summary
            WHERE {' AND '.join(arch_clauses)}
            GROUP BY archetype_id
            HAVING SUM(entries) > 0
            ORDER BY entries DESC, total_matches DESC, archetype_id ASC
            LIMIT ?
            """,
            [*base_params, query.top_n],
        ).fetchall()

        if not arch_rows:
            return MatchupMatrix(
                format_era_id=era_id,
                era_name=era_name,
                tournament_tier=query.tournament_tier,
                top_n=query.top_n,
                prior_strength=prior,
                eligible_tournaments=eligible_tournaments,
                total_matches=0,
                archetypes=(),
                cells=(),
            )

        archetypes = tuple(
            MatchupMatrixArchetype(
                archetype_id=str(row[0]),
                archetype_name=str(row[1]),
                entries=int(row[2]),
                meta_share=(int(row[2]) / total_slice_entries) if total_slice_entries > 0 else 0.0,
            )
            for row in arch_rows
        )
        selected_ids = [arch.archetype_id for arch in archetypes]
        placeholders = ", ".join("?" for _ in selected_ids)

        matchup_clauses = [
            *base_clauses,
            f"archetype_id IN ({placeholders})",
            f"opponent_archetype_id IN ({placeholders})",
        ]
        pair_rows = con.execute(
            f"""
            SELECT
                archetype_id,
                opponent_archetype_id,
                is_mirror,
                CAST(SUM(wins) AS INTEGER) AS wins,
                CAST(SUM(losses) AS INTEGER) AS losses,
                CAST(SUM(draws) AS INTEGER) AS draws,
                CAST(SUM(decisive_matches) AS INTEGER) AS decisive_matches,
                CAST(SUM(mirror_matches) AS INTEGER) AS mirror_matches,
                CAST(SUM(total_matches) AS INTEGER) AS total_matches
            FROM mart_matchups
            WHERE {' AND '.join(matchup_clauses)}
            GROUP BY archetype_id, opponent_archetype_id, is_mirror
            """,
            [*base_params, *selected_ids, *selected_ids],
        ).fetchall()

    counts_by_pair: dict[tuple[str, str], _PairCounts] = {
        (str(row[0]), str(row[1])): _PairCounts(
            is_mirror=bool(row[2]),
            wins=int(row[3]),
            losses=int(row[4]),
            draws=int(row[5]),
            decisive_matches=int(row[6]),
            mirror_matches=int(row[7]),
            total_matches=int(row[8]),
        )
        for row in pair_rows
    }

    grid: list[tuple[MatchupMatrixCell, ...]] = []
    matrix_total_matches = 0

    for row_idx, row_arch in enumerate(archetypes):
        row_cells: list[MatchupMatrixCell] = []
        for col_idx, col_arch in enumerate(archetypes):
            pair = counts_by_pair.get((row_arch.archetype_id, col_arch.archetype_id))
            if row_idx == col_idx:
                draws = pair.draws if pair is not None else 0
                mirror_matches = pair.mirror_matches if pair is not None else 0
                matrix_total_matches += mirror_matches
                row_cells.append(
                    MatchupMatrixCell(
                        archetype_id=row_arch.archetype_id,
                        archetype_name=row_arch.archetype_name,
                        opponent_archetype_id=col_arch.archetype_id,
                        opponent_archetype_name=col_arch.archetype_name,
                        is_mirror=True,
                        wins=0,
                        losses=0,
                        draws=draws,
                        decisive_matches=0,
                        mirror_matches=mirror_matches,
                        total_matches=mirror_matches,
                        raw_win_rate=0.5,
                        calibrated_win_rate=0.5,
                        ci_lower=0.5,
                        ci_upper=0.5,
                        draw_rate=(draws / mirror_matches) if mirror_matches > 0 else None,
                    )
                )
            elif pair is None or pair.total_matches == 0:
                row_cells.append(
                    MatchupMatrixCell(
                        archetype_id=row_arch.archetype_id,
                        archetype_name=row_arch.archetype_name,
                        opponent_archetype_id=col_arch.archetype_id,
                        opponent_archetype_name=col_arch.archetype_name,
                        is_mirror=False,
                        wins=0,
                        losses=0,
                        draws=0,
                        decisive_matches=0,
                        mirror_matches=0,
                        total_matches=0,
                        raw_win_rate=None,
                        calibrated_win_rate=None,
                        ci_lower=None,
                        ci_upper=None,
                        draw_rate=None,
                    )
                )
            else:
                if row_idx < col_idx:
                    matrix_total_matches += pair.total_matches
                raw_rate = (
                    pair.wins / pair.decisive_matches
                    if pair.decisive_matches > 0
                    else None
                )
                cal_rate = empirical_bayes_win_rate(
                    pair.wins, pair.decisive_matches, prior_strength=prior
                )
                ci_lo, ci_hi = wilson_ci_95(pair.wins, pair.decisive_matches)
                row_cells.append(
                    MatchupMatrixCell(
                        archetype_id=row_arch.archetype_id,
                        archetype_name=row_arch.archetype_name,
                        opponent_archetype_id=col_arch.archetype_id,
                        opponent_archetype_name=col_arch.archetype_name,
                        is_mirror=False,
                        wins=pair.wins,
                        losses=pair.losses,
                        draws=pair.draws,
                        decisive_matches=pair.decisive_matches,
                        mirror_matches=0,
                        total_matches=pair.total_matches,
                        raw_win_rate=raw_rate,
                        calibrated_win_rate=cal_rate,
                        ci_lower=ci_lo,
                        ci_upper=ci_hi,
                        draw_rate=(pair.draws / pair.total_matches)
                        if pair.total_matches > 0
                        else None,
                    )
                )
        grid.append(tuple(row_cells))

    return MatchupMatrix(
        format_era_id=era_id,
        era_name=era_name,
        tournament_tier=query.tournament_tier,
        top_n=query.top_n,
        prior_strength=prior,
        eligible_tournaments=eligible_tournaments,
        total_matches=matrix_total_matches,
        archetypes=archetypes,
        cells=tuple(grid),
    )
