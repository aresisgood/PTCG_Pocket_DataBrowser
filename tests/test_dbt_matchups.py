"""Seam tests for Bronze tournament Parquet -> dbt-duckdb -> Gold DuckDB mart_matchups."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pytest

from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from scraper.bronze_tournaments import TournamentBronzeOptions, collect_tournament_bronze
from scraper.tournament_dataset import InMemoryTournamentSource
from tests.dbt_helpers import make_test_card, run_dbt_build


def _entry(player: str, arch_id: str | None, arch_name: str | None, placing: int) -> dict[str, Any]:
    return {
        "player": player,
        "name": player,
        "placing": placing,
        "record": {"wins": 1, "losses": 0, "ties": 0},
        "deck": {"id": arch_id, "name": arch_name} if arch_id is not None else None,
        "decklist": {
            "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
        },
    }


def _build_matchup_bronze(tmp_path: Path) -> tuple[Path, Path]:
    cards = [
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/96",
            set_id="A1",
            number="96",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/10",
            set_id="B1",
            number="10",
            name="Darkrai ex",
            element="Darkness",
            set_name="Shining Horizon",
        ),
    ]
    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2026-09-01", "card_count": 286},
        {
            "set_id": "B1",
            "name": "Shining Horizon",
            "release_date": "2026-10-01",
            "card_count": 150,
        },
    ]
    cards_parquet = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        tmp_path / "bronze" / "cards.parquet",
    )

    tournaments: list[dict[str, Any]] = [
        {
            "id": "t_std",
            "game": "POCKET",
            "name": "B1 Standard Open",
            "date": "2026-10-20T12:00:00.000Z",
            "format": "STANDARD",
            "players": 64,
            "organizerId": 1,
        },
        {
            "id": "t_custom",
            "game": "POCKET",
            "name": "B1 Custom",
            "date": "2026-10-20T12:00:00.000Z",
            "format": "CUSTOM",
            "players": 160,
            "organizerId": 2,
        },
        {
            "id": "t_small",
            "game": "POCKET",
            "name": "B1 Small",
            "date": "2026-10-20T12:00:00.000Z",
            "format": None,
            "players": 24,
            "organizerId": 3,
        },
    ]
    standings: dict[str, list[dict[str, Any]]] = {
        "t_std": [
            _entry("p1", "pikachu-ex", "Pikachu ex", 1),
            _entry("p2", "pikachu-ex", "Pikachu ex", 2),
            _entry("d1", "darkrai-ex", "Darkrai ex", 3),
            _entry("m1", "mewtwo-ex", "Mewtwo ex", 4),
            _entry("c1", "charizard-ex", "Charizard ex", 5),
            _entry("u1", None, None, 6),
        ],
        "t_custom": [
            _entry("xc1", "pikachu-ex", "Pikachu ex", 1),
            _entry("xc2", "mewtwo-ex", "Mewtwo ex", 2),
        ],
        "t_small": [
            _entry("xs1", "pikachu-ex", "Pikachu ex", 1),
            _entry("xs2", "mewtwo-ex", "Mewtwo ex", 2),
        ],
    }

    std_pairings: list[dict[str, Any]] = [
        # pikachu-ex vs mewtwo-ex: 1-0 (small sample 100%)
        {"round": 1, "phase": 1, "table": 1, "player1": "p1", "player2": "m1", "winner": "p1"},
        # darkrai-ex vs mewtwo-ex: 6-0 (larger sample 100%)
        *[
            {
                "round": r,
                "phase": 1,
                "table": 10 + r,
                "player1": "d1",
                "player2": "m1",
                "winner": "d1",
            }
            for r in range(1, 7)
        ],
        # pikachu-ex vs darkrai-ex: 2W, 1L, 1D (4 raw matches, 3 decisive)
        {"round": 2, "phase": 1, "table": 1, "player1": "p1", "player2": "d1", "winner": "p1"},
        {"round": 3, "phase": 1, "table": 1, "player1": "p2", "player2": "d1", "winner": "p2"},
        {"round": 4, "phase": 1, "table": 1, "player1": "p1", "player2": "d1", "winner": "d1"},
        {"round": 5, "phase": 1, "table": 1, "player1": "p2", "player2": "d1", "winner": 0},
        # pikachu-ex vs charizard-ex: 0W, 0L, 1D (draw-only matchup)
        {"round": 6, "phase": 1, "table": 1, "player1": "p1", "player2": "c1", "winner": 0},
        # Mirror Match: pikachu-ex vs pikachu-ex (2 physical matches: 1 decisive + 1 draw)
        {"round": 7, "phase": 1, "table": 1, "player1": "p1", "player2": "p2", "winner": "p1"},
        {"round": 8, "phase": 1, "table": 1, "player1": "p1", "player2": "p2", "winner": 0},
        # Excluded noise: bye, unplayed, and unclassified match
        {"round": 8, "phase": 1, "table": None, "player1": "m1", "winner": -1},
        {"round": 8, "phase": 1, "table": 2, "player1": "c1", "player2": "m1", "winner": -1},
        {"round": 8, "phase": 1, "table": 3, "player1": "p1", "player2": "u1", "winner": "p1"},
    ]

    pairings: dict[str, list[dict[str, Any]]] = {
        "t_std": std_pairings,
        "t_custom": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "xc1",
                "player2": "xc2",
                "winner": "xc2",
            }
        ],
        "t_small": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "xs1",
                "player2": "xs2",
                "winner": "xs2",
            }
        ],
    }

    source = InMemoryTournamentSource(
        tournaments=tournaments,
        standings=standings,
        pairings=pairings,
    )
    tournaments_dir = tmp_path / "bronze"
    collect_tournament_bronze(
        TournamentBronzeOptions(after="2026-09-01", before="2026-10-31"),
        source,
        tournaments_dir,
        log=lambda _msg: None,
    )
    return cards_parquet, tournaments_dir


def test_dbt_mart_matchups_calibrates_symmetry_wilson_ci_and_mirrors(tmp_path: Path) -> None:
    cards_parquet, tournaments_dir = _build_matchup_bronze(tmp_path)
    duckdb_path = run_dbt_build(
        cards_parquet,
        tmp_path / "gold" / "analytics.duckdb",
        tmp_path,
        bronze_tournaments_dir=tournaments_dir,
    )

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        rows = con.execute(
            """
            SELECT
                format_era_id,
                tournament_tier,
                archetype_id,
                opponent_archetype_id,
                is_mirror,
                wins,
                losses,
                draws,
                decisive_matches,
                mirror_matches,
                total_matches,
                raw_win_rate,
                calibrated_win_rate,
                ci_lower,
                ci_upper,
                draw_rate
            FROM mart_matchups
            ORDER BY archetype_id, opponent_archetype_id
            """
        ).fetchall()

    by_pair = {(r[2], r[3]): r for r in rows}

    # Unclassified, CUSTOM, Small, bye, and unplayed matches never leak into mart_matchups
    assert all(r[0] == "B1" and r[1] == "Standard" for r in rows)
    assert all(r[2] != "unclassified" and r[3] != "unclassified" for r in rows)

    # 1. Mixed matchup: pikachu-ex vs darkrai-ex (2W, 1L, 1D; Beta(3,3) prior_strength=6)
    pika_vs_dark = by_pair[("pikachu-ex", "darkrai-ex")]
    dark_vs_pika = by_pair[("darkrai-ex", "pikachu-ex")]
    assert pika_vs_dark[4] is False
    assert pika_vs_dark[5:11] == (2, 1, 1, 3, 0, 4)
    assert pika_vs_dark[11] == pytest.approx(2 / 3)
    assert pika_vs_dark[12] == pytest.approx(5 / 9)  # (2 + 3) / (3 + 6)
    assert pika_vs_dark[13] == pytest.approx(0.207655, abs=1e-4)  # Wilson 95% lower for 2/3
    assert pika_vs_dark[14] == pytest.approx(0.938508, abs=1e-4)  # Wilson 95% upper for 2/3
    assert pika_vs_dark[15] == pytest.approx(0.25)

    # Bidirectional symmetry
    assert dark_vs_pika[5:11] == (1, 2, 1, 3, 0, 4)
    assert pika_vs_dark[12] + dark_vs_pika[12] == pytest.approx(1.0)
    assert pika_vs_dark[13] + dark_vs_pika[14] == pytest.approx(1.0)
    assert pika_vs_dark[14] + dark_vs_pika[13] == pytest.approx(1.0)

    # 2. Sample-size monotonicity: both 1-0 and 6-0 have raw=1.0; n=6 shrinks less than n=1
    small_100 = by_pair[("pikachu-ex", "mewtwo-ex")]
    large_100 = by_pair[("darkrai-ex", "mewtwo-ex")]
    assert small_100[11] == pytest.approx(1.0)
    assert large_100[11] == pytest.approx(1.0)
    assert small_100[12] == pytest.approx(4 / 7)  # (1 + 3) / (1 + 6)
    assert large_100[12] == pytest.approx(9 / 12)  # (6 + 3) / (6 + 6)
    assert 0.5 < small_100[12] < large_100[12] < 1.0
    assert (large_100[14] - large_100[13]) < (small_100[14] - small_100[13])

    # 3. Draw-only matchup: pikachu-ex vs charizard-ex (0W, 0L, 1D)
    draw_only = by_pair[("pikachu-ex", "charizard-ex")]
    assert draw_only[5:11] == (0, 0, 1, 0, 0, 1)
    assert draw_only[11] is None
    assert draw_only[12] == pytest.approx(0.5)
    assert draw_only[13] == pytest.approx(0.0)
    assert draw_only[14] == pytest.approx(1.0)
    assert draw_only[15] == pytest.approx(1.0)

    # 4. Diagonal Mirror Match: fixed 50%, exact physical mirror count, does not pollute non-mirror
    pika_mirror = by_pair[("pikachu-ex", "pikachu-ex")]
    assert pika_mirror[4] is True
    assert pika_mirror[5:11] == (0, 0, 1, 0, 2, 2)  # 2 physical mirror matches (1 decisive, 1 draw)
    assert pika_mirror[11] == pytest.approx(0.5)
    assert pika_mirror[12] == pytest.approx(0.5)
    assert pika_mirror[13] == pytest.approx(0.5)
    assert pika_mirror[14] == pytest.approx(0.5)
    assert pika_mirror[15] == pytest.approx(0.5)

    # Zero-mirror Archetype still gets a 50% diagonal row with mirror_matches=0
    mewtwo_mirror = by_pair[("mewtwo-ex", "mewtwo-ex")]
    assert mewtwo_mirror[4] is True
    assert mewtwo_mirror[5:11] == (0, 0, 0, 0, 0, 0)
    assert mewtwo_mirror[12] == pytest.approx(0.5)
    assert mewtwo_mirror[15] is None

    # Non-mirror wins across pikachu-ex rows = 2 (darkrai) + 1 (mewtwo) = 3 (mirrors don't pollute)
    pika_non_mirror_wins = sum(r[5] for r in rows if r[2] == "pikachu-ex")
    pika_non_mirror_losses = sum(r[6] for r in rows if r[2] == "pikachu-ex")
    assert pika_non_mirror_wins == 3
    assert pika_non_mirror_losses == 1
