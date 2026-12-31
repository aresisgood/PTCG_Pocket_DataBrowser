"""Seam tests for Bronze tournament Parquet -> dbt-duckdb -> Gold DuckDB meta models."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest

from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from scraper.bronze_tournaments import TournamentBronzeOptions, collect_tournament_bronze
from scraper.tournament_dataset import InMemoryTournamentSource
from tests.dbt_helpers import make_test_card, run_dbt_build


def _build_synthetic_bronze(tmp_path: Path) -> tuple[Path, Path]:
    cards = [
        # Alt-art pair of the same functional Card (Pikachu ex)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/96",
            set_id="A1",
            number="96",
            rarity="Four Diamond",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/259",
            set_id="A1",
            number="259",
            rarity="Two Star",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/132",
            set_id="A1",
            number="132",
            name="Gardevoir",
            element="Psychic",
            stage="Stage 2",
            hp=110,
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/10",
            set_id="B1",
            number="10",
            name="Darkrai ex",
            element="Darkness",
            stage="Basic",
            hp=140,
            set_name="Shining Horizon",
        ),
    ]
    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2026-09-01", "card_count": 286},
        {
            "set_id": "B1",
            "name": "Shining Horizon",
            "release_date": "2026-10-15",
            "card_count": 150,
        },
    ]
    cards_parquet = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        tmp_path / "bronze" / "cards.parquet",
    )

    tournaments: list[dict[str, Any]] = [
        {
            "id": "t_custom",
            "game": "POCKET",
            "name": "Custom Rules Big Event",
            "date": "2026-10-20T12:00:00.000Z",
            "format": "CUSTOM",
            "players": 200,
            "organizerId": 10,
        },
        {
            "id": "t_small",
            "game": "POCKET",
            "name": "Small Local Cup",
            "date": "2026-10-18T12:00:00.000Z",
            "format": None,
            "players": 32,
            "organizerId": 11,
        },
        {
            "id": "t_std",
            "game": "POCKET",
            "name": "Standard Open #1",
            "date": "2026-10-20T15:00:00.000Z",
            "format": None,
            "players": 64,
            "organizerId": 12,
        },
        {
            "id": "t_major",
            "game": "POCKET",
            "name": "Major Championship",
            "date": "2026-09-10T15:00:00.000Z",
            "format": "STANDARD",
            "players": 150,
            "organizerId": 13,
        },
    ]
    standings: dict[str, list[dict[str, Any]]] = {
        "t_custom": [
            {
                "player": "c1",
                "name": "Custom One",
                "placing": 1,
                "record": {"wins": 1, "losses": 0, "ties": 0},
                "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
                "decklist": {
                    "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
                },
            },
            {
                "player": "c2",
                "name": "Custom Two",
                "placing": 2,
                "record": {"wins": 0, "losses": 1, "ties": 0},
                "deck": {"id": "darkrai-ex", "name": "Darkrai ex"},
                "decklist": {
                    "pokemon": [{"set": "B1", "number": "10", "name": "Darkrai ex", "count": 2}]
                },
            },
        ],
        "t_small": [
            {
                "player": "s1",
                "name": "Small One",
                "placing": 1,
                "record": {"wins": 1, "losses": 0, "ties": 0},
                "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
                "decklist": {
                    "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
                },
            },
            {
                "player": "s2",
                "name": "Small Two",
                "placing": 2,
                "record": {"wins": 0, "losses": 1, "ties": 0},
                "deck": {"id": "darkrai-ex", "name": "Darkrai ex"},
                "decklist": {
                    "pokemon": [{"set": "B1", "number": "10", "name": "Darkrai ex", "count": 2}]
                },
            },
        ],
        "t_std": [
            {
                "player": "p1",
                "name": "Alice",
                "placing": 2,
                "record": {"wins": 2, "losses": 1, "ties": 0},
                "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
                # Mixed alt-art A1-96 + A1-259 must collapse into 1 Card with count=2
                "decklist": {
                    "pokemon": [
                        {"set": "A1", "number": "96", "name": "Pikachu ex", "count": 1},
                        {"set": "A1", "number": "259", "name": "Pikachu ex", "count": 1},
                        {"set": "A1", "number": "132", "name": "Gardevoir", "count": 2},
                    ]
                },
            },
            {
                "player": "p2",
                "name": "Bob",
                "placing": 3,
                "record": {"wins": 0, "losses": 1, "ties": 1},
                "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
                "decklist": {
                    "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
                },
            },
            {
                "player": "p3",
                "name": "Cara",
                "placing": 1,
                "record": {"wins": 1, "losses": 1, "ties": 0},
                "deck": {"id": "darkrai-ex", "name": "Darkrai ex"},
                "decklist": {
                    "pokemon": [{"set": "B1", "number": "10", "name": "Darkrai ex", "count": 2}]
                },
            },
            {
                "player": "p4",
                "name": "Dan",
                "placing": 4,
                "record": {"wins": 0, "losses": 0, "ties": 1},
                "deck": None,
                "decklist": None,
            },
            {
                "player": "p5",
                "name": "Eve",
                "placing": 5,
                "record": {"wins": 1, "losses": 0, "ties": 0},
                "deck": None,
                "decklist": None,
            },
        ],
        "t_major": [
            {
                "player": "m1",
                "name": "Major One",
                "placing": 1,
                "record": {"wins": 1, "losses": 0, "ties": 0},
                "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
                "decklist": {
                    "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
                },
            },
            {
                "player": "m2",
                "name": "Major Two",
                "placing": 2,
                "record": {"wins": 0, "losses": 1, "ties": 0},
                "deck": {"id": "darkrai-ex", "name": "Darkrai ex"},
                "decklist": {
                    "pokemon": [{"set": "B1", "number": "10", "name": "Darkrai ex", "count": 2}]
                },
            },
        ],
    }
    pairings: dict[str, list[dict[str, Any]]] = {
        "t_custom": [
            {"round": 1, "phase": 1, "table": 1, "player1": "c1", "player2": "c2", "winner": "c1"},
        ],
        "t_small": [
            {"round": 1, "phase": 1, "table": 1, "player1": "s1", "player2": "s2", "winner": "s1"},
        ],
        "t_std": [
            # R1 Swiss: p1 (pikachu) beats p3 (darkrai)
            {"round": 1, "phase": 1, "table": 1, "player1": "p1", "player2": "p3", "winner": "p1"},
            # R1 Swiss: p2 (pikachu) draws p4 (unclassified)
            {"round": 1, "phase": 1, "table": 2, "player1": "p2", "player2": "p4", "winner": 0},
            # R2 Swiss: Mirror Match p1 (pikachu) beats p2 (pikachu)
            {"round": 2, "phase": 1, "table": 1, "player1": "p1", "player2": "p2", "winner": "p1"},
            # R2 Swiss: Bye for p3 -> must be excluded
            {"round": 2, "phase": 1, "table": None, "player1": "p3", "winner": -1},
            # R2 Swiss: Unplayed match p4 vs p3 -> must be excluded
            {"round": 2, "phase": 1, "table": 2, "player1": "p4", "player2": "p3", "winner": -1},
            # R2 Swiss: Two unclassified entries playing each other -> NOT a Mirror Match
            {"round": 2, "phase": 1, "table": 3, "player1": "p4", "player2": "p5", "winner": "p5"},
            # R3 Top Cut: p3 (darkrai) beats p1 (pikachu)
            {
                "round": 3,
                "phase": 2,
                "match": "T2-1",
                "player1": "p1",
                "player2": "p3",
                "winner": "p3",
            },
        ],
        "t_major": [
            {"round": 1, "phase": 1, "table": 1, "player1": "m1", "player2": "m2", "winner": "m1"},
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


def test_dbt_build_produces_eligible_tournaments_card_aligned_decks_matches_and_meta_summary(
    tmp_path: Path,
) -> None:
    cards_parquet, tournaments_dir = _build_synthetic_bronze(tmp_path)
    duckdb_path = run_dbt_build(
        cards_parquet,
        tmp_path / "gold" / "analytics.duckdb",
        tmp_path,
        bronze_tournaments_dir=tournaments_dir,
    )

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        dim_t = con.execute(
            """
            SELECT
                tournament_id, format, tournament_tier, is_eligible,
                format_era_id, has_swiss, has_top_cut
            FROM dim_tournament
            ORDER BY tournament_id
            """
        ).fetchall()

        p1_cards = con.execute(
            """
            SELECT card_name, card_count, is_catalog_matched, print_ids
            FROM fct_entry_cards
            WHERE entry_id = 't_std:p1'
            ORDER BY card_name
            """
        ).fetchall()

        std_matches = con.execute(
            """
            SELECT match_id, perspective, phase, result_status, outcome, is_mirror, is_draw
            FROM fct_matches
            WHERE tournament_id = 't_std'
            ORDER BY match_id, perspective
            """
        ).fetchall()

        meta_rows = con.execute(
            """
            SELECT
                format_era_id,
                tournament_tier,
                tournament_date,
                archetype_id,
                entries,
                meta_share,
                top_cut_entries,
                top_cut_rate,
                total_matches,
                mirror_matches,
                draws,
                non_mirror_wins,
                non_mirror_losses,
                non_mirror_win_rate,
                draw_rate,
                swiss_matches,
                swiss_non_mirror_wins,
                swiss_non_mirror_losses,
                swiss_draws,
                top_cut_matches,
                top_cut_non_mirror_wins,
                top_cut_non_mirror_losses,
                top_cut_draws
            FROM mart_meta_summary
            ORDER BY tournament_date, tournament_tier, archetype_id
            """
        ).fetchall()

    # 1. dim_tournament excludes CUSTOM, classifies tiers, eligibility, and Format Era
    assert dim_t == [
        ("t_major", "STANDARD", "Major", True, "A1", True, False),
        ("t_small", "STANDARD", "Small", False, "B1", True, False),
        ("t_std", "STANDARD", "Standard", True, "B1", True, True),
    ]

    # 2. fct_entry_cards collapses alt-art A1-96 + A1-259 into 1 functional Card (count=2)
    assert p1_cards == [
        ("Gardevoir", 2, True, "A1-132"),
        ("Pikachu ex", 2, True, "A1-259,A1-96"),
    ]

    # 3. fct_matches excludes bye (index 3) and unplayed (index 4); 5 valid matches -> 10 rows
    # Unclassified vs unclassified (index 5) must NOT be marked is_mirror=True
    assert len(std_matches) == 10
    assert {row[3] for row in std_matches} == {"win", "draw"}
    mirror_rows = [row for row in std_matches if row[5] is True]
    assert len(mirror_rows) == 2
    assert {row[0] for row in mirror_rows} == {"t_std:2"}
    unclassified_match_rows = [row for row in std_matches if row[0] == "t_std:5"]
    assert len(unclassified_match_rows) == 2
    assert all(row[5] is False for row in unclassified_match_rows)
    top_cut_rows = [row for row in std_matches if row[2] == "top_cut"]
    assert len(top_cut_rows) == 2
    assert {row[0] for row in top_cut_rows} == {"t_std:6"}

    # 4. mart_meta_summary excludes t_custom and t_small; exact metrics for t_major + t_std
    by_key = {(row[0], row[1], row[2], row[3]): row for row in meta_rows}
    assert set(by_key.keys()) == {
        ("A1", "Major", date(2026, 9, 10), "darkrai-ex"),
        ("A1", "Major", date(2026, 9, 10), "pikachu-ex"),
        ("B1", "Standard", date(2026, 10, 20), "darkrai-ex"),
        ("B1", "Standard", date(2026, 10, 20), "pikachu-ex"),
        ("B1", "Standard", date(2026, 10, 20), "unclassified"),
    }

    # Swiss-only tournament t_major has top_cut_rate=None (not 0.0)
    assert by_key[("A1", "Major", date(2026, 9, 10), "pikachu-ex")][7] is None

    pika_std = by_key[("B1", "Standard", date(2026, 10, 20), "pikachu-ex")]
    assert pika_std[4] == 2  # entries (out of 5)
    assert pika_std[5] == pytest.approx(0.4)  # meta_share = 2/5
    assert pika_std[6] == 1  # top_cut_entries
    assert pika_std[7] == pytest.approx(0.5)  # top_cut_rate
    assert pika_std[8] == 5  # total_matches (excludes bye & unplayed)
    assert pika_std[9] == 2  # mirror_matches
    assert pika_std[10] == 1  # draws
    assert pika_std[11] == 1  # non_mirror_wins
    assert pika_std[12] == 1  # non_mirror_losses
    assert pika_std[13] == pytest.approx(0.5)  # non_mirror_win_rate = 1 / (1 + 1)
    assert pika_std[14] == pytest.approx(0.2)  # draw_rate = 1 / 5
    assert pika_std[15:19] == (4, 1, 0, 1)  # swiss breakdown
    assert pika_std[19:23] == (1, 0, 1, 0)  # top_cut breakdown

    darkrai_std = by_key[("B1", "Standard", date(2026, 10, 20), "darkrai-ex")]
    assert darkrai_std[4] == 1
    assert darkrai_std[5] == pytest.approx(0.2)
    assert darkrai_std[6] == 1
    assert darkrai_std[7] == pytest.approx(1.0)
    assert darkrai_std[8] == 2  # bye & unplayed excluded
    assert darkrai_std[13] == pytest.approx(0.5)
    assert darkrai_std[14] == pytest.approx(0.0)

    # Unclassified: 2 entries (p4, p5), 1 draw + 2 non-mirror appearances (p5 beats p4)
    unclassified_std = by_key[("B1", "Standard", date(2026, 10, 20), "unclassified")]
    assert unclassified_std[4] == 2
    assert unclassified_std[5] == pytest.approx(0.4)
    assert unclassified_std[8] == 3
    assert unclassified_std[9] == 0  # unclassified vs unclassified is NOT mirror
    assert unclassified_std[10] == 1
    assert unclassified_std[13] == pytest.approx(0.5)  # 1 win, 1 loss (draw excluded)
    assert unclassified_std[14] == pytest.approx(1 / 3)
