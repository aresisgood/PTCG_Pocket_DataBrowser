"""Seam tests for AnalysisEngine Gold DuckDB calibrated matchup matrix queries."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    MatchupMatrixQuery,
)
from tests.dbt_helpers import build_synthetic_meta_gold_duckdb


@pytest.fixture(scope="module")
def matchup_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_meta_gold_duckdb(tmp_path_factory.mktemp("matchup_matrix_gold"))


def test_matchup_matrix_filters_by_era_tier_and_top_n_with_symmetry_and_mirrors(
    matchup_gold_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(matchup_gold_duckdb)

    # 1. Full Era B1 across all eligible tiers (Standard + Major)
    matrix = engine.matchup_matrix(MatchupMatrixQuery(format_era_id="B1", top_n=10))
    assert matrix.format_era_id == "B1"
    assert matrix.era_name == "Shining Horizon"
    assert matrix.tournament_tier == "all"
    assert matrix.eligible_tournaments == 3
    assert matrix.total_matches == 8
    assert [a.archetype_id for a in matrix.archetypes] == [
        "pikachu-ex",
        "darkrai-ex",
        "mewtwo-ex",
    ]
    assert len(matrix.cells) == 3
    assert all(len(row) == 3 for row in matrix.cells)

    # Diagonal Mirror Match cells
    pika_mirror = matrix.cell_for("pikachu-ex", "pikachu-ex")
    assert pika_mirror is not None
    assert pika_mirror.is_mirror is True
    assert pika_mirror.mirror_matches == 1
    assert pika_mirror.total_matches == 1
    assert pika_mirror.wins == 0
    assert pika_mirror.losses == 0
    assert pika_mirror.calibrated_win_rate == pytest.approx(0.5)
    assert pika_mirror.ci_lower == pytest.approx(0.5)
    assert pika_mirror.ci_upper == pytest.approx(0.5)

    dark_mirror = matrix.cell_for("darkrai-ex", "darkrai-ex")
    assert dark_mirror is not None
    assert dark_mirror.is_mirror is True
    assert dark_mirror.mirror_matches == 0
    assert dark_mirror.calibrated_win_rate == pytest.approx(0.5)

    # Aggregated across Standard + Major: pikachu-ex vs darkrai-ex is 2W-2L-0D
    pika_vs_dark = matrix.cell_for("pikachu-ex", "darkrai-ex")
    dark_vs_pika = matrix.cell_for("darkrai-ex", "pikachu-ex")
    assert pika_vs_dark is not None and dark_vs_pika is not None
    assert (pika_vs_dark.wins, pika_vs_dark.losses, pika_vs_dark.draws) == (2, 2, 0)
    assert pika_vs_dark.total_matches == 4
    assert pika_vs_dark.raw_win_rate == pytest.approx(0.5)
    assert pika_vs_dark.calibrated_win_rate == pytest.approx(0.5)
    assert pika_vs_dark.ci_lower is not None and pika_vs_dark.ci_upper is not None
    assert (
        0.0
        <= pika_vs_dark.ci_lower
        <= pika_vs_dark.calibrated_win_rate
        <= pika_vs_dark.ci_upper
        <= 1.0
    )
    assert pika_vs_dark.calibrated_win_rate + dark_vs_pika.calibrated_win_rate == pytest.approx(1.0)
    assert dark_vs_pika.ci_lower is not None and dark_vs_pika.ci_upper is not None
    assert pika_vs_dark.ci_lower + dark_vs_pika.ci_upper == pytest.approx(1.0)

    # pikachu-ex vs mewtwo-ex: 1W-0L-1D -> raw=1.0, EB=(1+3)/(1+6)=4/7, draw_rate=0.5
    pika_vs_mew = matrix.cell_for("pikachu-ex", "mewtwo-ex")
    mew_vs_pika = matrix.cell_for("mewtwo-ex", "pikachu-ex")
    assert pika_vs_mew is not None and mew_vs_pika is not None
    assert (pika_vs_mew.wins, pika_vs_mew.losses, pika_vs_mew.draws) == (1, 0, 1)
    assert pika_vs_mew.total_matches == 2
    assert pika_vs_mew.raw_win_rate == pytest.approx(1.0)
    assert pika_vs_mew.calibrated_win_rate == pytest.approx(4 / 7)
    assert pika_vs_mew.draw_rate == pytest.approx(0.5)
    assert mew_vs_pika.calibrated_win_rate == pytest.approx(3 / 7)

    # 2. Tier filter: Major only (unplayed pair pikachu-ex vs mewtwo-ex has None rates)
    major = engine.matchup_matrix(
        MatchupMatrixQuery(format_era_id="B1", tournament_tier="Major", top_n=10)
    )
    assert major.eligible_tournaments == 1
    assert major.total_matches == 3
    assert major.archetypes[0].archetype_id == "darkrai-ex"
    dark_vs_pika_major = major.cell_for("darkrai-ex", "pikachu-ex")
    assert dark_vs_pika_major is not None
    assert (dark_vs_pika_major.wins, dark_vs_pika_major.losses) == (2, 0)
    assert dark_vs_pika_major.calibrated_win_rate == pytest.approx(5 / 8)

    unplayed = major.cell_for("pikachu-ex", "mewtwo-ex")
    assert unplayed is not None
    assert unplayed.is_mirror is False
    assert unplayed.total_matches == 0
    assert unplayed.raw_win_rate is None
    assert unplayed.calibrated_win_rate is None
    assert unplayed.ci_lower is None
    assert unplayed.ci_upper is None

    # 3. Top N truncation: top_n=2 keeps only pikachu-ex and darkrai-ex
    top2 = engine.matchup_matrix(MatchupMatrixQuery(format_era_id="B1", top_n=2))
    assert [a.archetype_id for a in top2.archetypes] == ["pikachu-ex", "darkrai-ex"]
    assert len(top2.cells) == 2
    assert all(len(row) == 2 for row in top2.cells)
    assert top2.total_matches == 5  # 4 non-mirror + 1 pikachu mirror
    assert top2.cell_for("pikachu-ex", "mewtwo-ex") is None

    # 4. Different Format Era (A1) and empty Format Era (C1)
    era_a1 = engine.matchup_matrix(MatchupMatrixQuery(format_era_id="A1"))
    assert era_a1.eligible_tournaments == 1
    assert era_a1.total_matches == 1
    assert {a.archetype_id for a in era_a1.archetypes} == {"mewtwo-ex", "pikachu-ex"}

    empty_c1 = engine.matchup_matrix(MatchupMatrixQuery(format_era_id="C1"))
    assert empty_c1.eligible_tournaments == 0
    assert empty_c1.total_matches == 0
    assert empty_c1.archetypes == ()
    assert empty_c1.cells == ()


def test_matchup_matrix_query_validation_and_missing_table_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        MatchupMatrixQuery(tournament_tier="Small")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MatchupMatrixQuery(top_n=0)
    with pytest.raises(ValueError):
        MatchupMatrixQuery(top_n=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MatchupMatrixQuery(prior_strength=0.0)
    with pytest.raises(ValueError):
        MatchupMatrixQuery(prior_strength=10.0)  # exceeds 2 * z^2 Wilson CI compatibility bound
    with pytest.raises(ValueError):
        MatchupMatrixQuery(prior_strength=float("nan"))

    # DuckDB missing mart_matchups raises AnalysisArtifactError
    db_path = tmp_path / "missing_matchups.duckdb"
    with duckdb.connect(str(db_path)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    engine = AnalysisEngine.from_duckdb(db_path)
    with pytest.raises(AnalysisArtifactError, match="mart_matchups"):
        engine.matchup_matrix()
