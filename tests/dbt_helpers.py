"""Shared synthetic Bronze card fixtures and dbt build runner for seam tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from project_config import DBT_PROJECT_DIR
from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from scraper.bronze_tournaments import TournamentBronzeOptions, collect_tournament_bronze
from scraper.models import CardSchema
from scraper.tournament_dataset import InMemoryTournamentSource

_EMPTY_TOURNAMENT_SCHEMAS: dict[str, pa.Schema] = {
    "tournaments": pa.schema(
        [
            pa.field("tournament_id", pa.string(), nullable=False),
            pa.field("name", pa.string(), nullable=False),
            pa.field("game", pa.string(), nullable=False),
            pa.field("date", pa.string(), nullable=False),
            pa.field("tournament_date", pa.string(), nullable=False),
            pa.field("format", pa.string(), nullable=True),
            pa.field("players", pa.int64(), nullable=False),
            pa.field("organizer_id", pa.int64(), nullable=True),
            pa.field("year_month", pa.string(), nullable=False),
        ]
    ),
    "entries": pa.schema(
        [
            pa.field("tournament_id", pa.string(), nullable=False),
            pa.field("player_id", pa.string(), nullable=False),
            pa.field("player_name", pa.string(), nullable=True),
            pa.field("country", pa.string(), nullable=True),
            pa.field("placing", pa.int64(), nullable=True),
            pa.field("wins", pa.int64(), nullable=False),
            pa.field("losses", pa.int64(), nullable=False),
            pa.field("ties", pa.int64(), nullable=False),
            pa.field("drop_round", pa.int64(), nullable=True),
            pa.field("archetype_id", pa.string(), nullable=True),
            pa.field("archetype_name", pa.string(), nullable=True),
            pa.field("has_decklist", pa.bool_(), nullable=False),
            pa.field("decklist_card_count", pa.int64(), nullable=False),
            pa.field("is_multi_deck", pa.bool_(), nullable=False),
            pa.field("year_month", pa.string(), nullable=False),
        ]
    ),
    "entry_cards": pa.schema(
        [
            pa.field("tournament_id", pa.string(), nullable=False),
            pa.field("player_id", pa.string(), nullable=False),
            pa.field("card_category", pa.string(), nullable=False),
            pa.field("set_code", pa.string(), nullable=False),
            pa.field("card_number", pa.string(), nullable=False),
            pa.field("card_name", pa.string(), nullable=False),
            pa.field("count", pa.int64(), nullable=False),
            pa.field("year_month", pa.string(), nullable=False),
        ]
    ),
    "matches": pa.schema(
        [
            pa.field("tournament_id", pa.string(), nullable=False),
            pa.field("match_index", pa.int64(), nullable=False),
            pa.field("round", pa.int64(), nullable=True),
            pa.field("phase_code", pa.int64(), nullable=True),
            pa.field("phase", pa.string(), nullable=False),
            pa.field("table_number", pa.int64(), nullable=True),
            pa.field("bracket_match", pa.string(), nullable=True),
            pa.field("player1_id", pa.string(), nullable=False),
            pa.field("player2_id", pa.string(), nullable=True),
            pa.field("winner_player_id", pa.string(), nullable=True),
            pa.field("result_status", pa.string(), nullable=False),
            pa.field("year_month", pa.string(), nullable=False),
        ]
    ),
}


def write_empty_bronze_tournaments(base_dir: Path) -> Path:
    """Create empty schema-valid Hive-partitioned Bronze tournament Parquet tables."""
    for table_name, schema in _EMPTY_TOURNAMENT_SCHEMAS.items():
        part_path = base_dir / table_name / "year_month=1970-01" / "data.parquet"
        part_path.parent.mkdir(parents=True, exist_ok=True)
        empty_table = pa.Table.from_pylist([], schema=schema)
        pq.write_table(empty_table, part_path)
    return base_dir


def make_test_card(**overrides: object) -> CardSchema:
    """Build a valid CardSchema with sensible Pokemon defaults for test fixtures."""
    base: dict[str, object] = {
        "url": "https://pocket.limitlesstcg.com/cards/A1/1",
        "set_id": "A1",
        "number": "1",
        "name": "Pikachu ex",
        "card_type": "pokemon",
        "trainer_type": "",
        "element": "Lightning",
        "stage": "Basic",
        "evolves_from": "",
        "hp": 120,
        "weakness": "Fighting",
        "retreat_cost": 1,
        "ability_name": "",
        "ability_text": "",
        "attacks": [
            {
                "cost": ["L", "L"],
                "name": "Circle Circuit",
                "damage": "30x",
                "effect": "30 damage for each Benched Lightning Pokemon.",
            }
        ],
        "effect": "",
        "rarity": "Four Diamond",
        "pack": "Pikachu",
        "illustrator": "Artist A",
        "set_name": "Genetic Apex",
        "image_url": "",
    }
    base.update(overrides)
    return CardSchema.from_dict(base)


def run_dbt_build(
    bronze_parquet: Path,
    duckdb_path: Path,
    work_dir: Path,
    *,
    bronze_tournaments_dir: Path | None = None,
) -> Path:
    """Run dbt build against synthetic Bronze Parquet inputs into a temporary DuckDB."""
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    tournaments_dir = (
        bronze_tournaments_dir
        if bronze_tournaments_dir is not None
        else write_empty_bronze_tournaments(work_dir / "_empty_bronze_tournaments")
    )
    dbt_exe = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    env = os.environ.copy()
    env["PTCG_BRONZE_CARDS_PARQUET"] = bronze_parquet.as_posix()
    env["PTCG_BRONZE_TOURNAMENTS_PARQUET"] = (
        tournaments_dir / "tournaments" / "year_month=*" / "data.parquet"
    ).as_posix()
    env["PTCG_BRONZE_ENTRIES_PARQUET"] = (
        tournaments_dir / "entries" / "year_month=*" / "data.parquet"
    ).as_posix()
    env["PTCG_BRONZE_ENTRY_CARDS_PARQUET"] = (
        tournaments_dir / "entry_cards" / "year_month=*" / "data.parquet"
    ).as_posix()
    env["PTCG_BRONZE_MATCHES_PARQUET"] = (
        tournaments_dir / "matches" / "year_month=*" / "data.parquet"
    ).as_posix()
    env["PTCG_DUCKDB_PATH"] = duckdb_path.as_posix()
    result = subprocess.run(
        [
            str(dbt_exe),
            "build",
            "--project-dir",
            str(DBT_PROJECT_DIR),
            "--profiles-dir",
            str(DBT_PROJECT_DIR),
            "--target-path",
            str(work_dir / "dbt_target"),
            "--log-path",
            str(work_dir / "dbt_logs"),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"dbt build failed (exit {result.returncode}):\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return duckdb_path


def _meta_entry(
    player: str,
    archetype_id: str,
    archetype_name: str,
    *,
    placing: int,
) -> dict[str, Any]:
    return {
        "player": player,
        "name": player,
        "placing": placing,
        "record": {"wins": 1, "losses": 0, "ties": 0},
        "deck": {"id": archetype_id, "name": archetype_name},
        "decklist": {
            "pokemon": [{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}]
        },
    }


def build_synthetic_meta_gold_duckdb(work_dir: Path) -> Path:
    """Build a multi-era, multi-week, multi-tier Gold DuckDB for meta seam tests."""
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
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/C1/1",
            set_id="C1",
            number="1",
            name="Future Mon",
            element="Grass",
            set_name="Future Horizon",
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
        {
            "set_id": "C1",
            "name": "Future Horizon",
            "release_date": "2026-12-01",
            "card_count": 120,
        },
    ]
    cards_parquet = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        work_dir / "bronze" / "cards.parquet",
    )

    tournaments: list[dict[str, Any]] = [
        {
            "id": "t_a1_std",
            "game": "POCKET",
            "name": "Era A1 Standard",
            "date": "2026-09-10T12:00:00.000Z",
            "format": None,
            "players": 64,
            "organizerId": 1,
        },
        {
            "id": "t_b1_w1_std",
            "game": "POCKET",
            "name": "B1 Week 1 Standard",
            "date": "2026-10-05T12:00:00.000Z",
            "format": None,
            "players": 60,
            "organizerId": 2,
        },
        {
            "id": "t_b1_w3_major",
            "game": "POCKET",
            "name": "B1 Week 3 Major",
            "date": "2026-10-19T12:00:00.000Z",
            "format": "STANDARD",
            "players": 150,
            "organizerId": 3,
        },
        {
            "id": "t_b1_w4_std",
            "game": "POCKET",
            "name": "B1 Week 4 Standard",
            "date": "2026-10-30T12:00:00.000Z",
            "format": None,
            "players": 80,
            "organizerId": 4,
        },
        {
            "id": "t_b1_custom",
            "game": "POCKET",
            "name": "B1 Custom",
            "date": "2026-10-30T12:00:00.000Z",
            "format": "CUSTOM",
            "players": 200,
            "organizerId": 5,
        },
        {
            "id": "t_b1_small",
            "game": "POCKET",
            "name": "B1 Small",
            "date": "2026-10-30T12:00:00.000Z",
            "format": None,
            "players": 20,
            "organizerId": 6,
        },
    ]
    standings: dict[str, list[dict[str, Any]]] = {
        "t_a1_std": [
            _meta_entry("a1", "mewtwo-ex", "Mewtwo ex", placing=1),
            _meta_entry("a2", "pikachu-ex", "Pikachu ex", placing=2),
        ],
        "t_b1_w1_std": [
            _meta_entry("w1_p1", "pikachu-ex", "Pikachu ex", placing=1),
            _meta_entry("w1_p2", "darkrai-ex", "Darkrai ex", placing=2),
        ],
        "t_b1_w3_major": [
            _meta_entry("m_p1", "darkrai-ex", "Darkrai ex", placing=1),
            _meta_entry("m_p2", "darkrai-ex", "Darkrai ex", placing=2),
            _meta_entry("m_p3", "pikachu-ex", "Pikachu ex", placing=3),
            _meta_entry("m_p4", "mewtwo-ex", "Mewtwo ex", placing=4),
        ],
        "t_b1_w4_std": [
            _meta_entry("w4_p1", "pikachu-ex", "Pikachu ex", placing=1),
            _meta_entry("w4_p2", "pikachu-ex", "Pikachu ex", placing=2),
            _meta_entry("w4_p3", "darkrai-ex", "Darkrai ex", placing=3),
            _meta_entry("w4_p4", "mewtwo-ex", "Mewtwo ex", placing=4),
        ],
        "t_b1_custom": [
            _meta_entry("c1", "custom-deck", "Custom Deck", placing=1),
            _meta_entry("c2", "pikachu-ex", "Pikachu ex", placing=2),
        ],
        "t_b1_small": [
            _meta_entry("s1", "small-deck", "Small Deck", placing=1),
            _meta_entry("s2", "pikachu-ex", "Pikachu ex", placing=2),
        ],
    }
    pairings: dict[str, list[dict[str, Any]]] = {
        "t_a1_std": [
            {"round": 1, "phase": 1, "table": 1, "player1": "a1", "player2": "a2", "winner": "a1"},
        ],
        "t_b1_w1_std": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "w1_p1",
                "player2": "w1_p2",
                "winner": "w1_p1",
            },
        ],
        "t_b1_w3_major": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "m_p1",
                "player2": "m_p3",
                "winner": "m_p1",
            },
            {
                "round": 1,
                "phase": 1,
                "table": 2,
                "player1": "m_p2",
                "player2": "m_p4",
                "winner": "m_p2",
            },
            {
                "round": 2,
                "phase": 2,
                "match": "T2-1",
                "player1": "m_p1",
                "player2": "m_p3",
                "winner": "m_p1",
            },
        ],
        "t_b1_w4_std": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "w4_p1",
                "player2": "w4_p3",
                "winner": "w4_p1",
            },
            {
                "round": 1,
                "phase": 1,
                "table": 2,
                "player1": "w4_p2",
                "player2": "w4_p4",
                "winner": 0,
            },
            {
                "round": 2,
                "phase": 1,
                "table": 1,
                "player1": "w4_p1",
                "player2": "w4_p2",
                "winner": "w4_p1",
            },
            {"round": 2, "phase": 1, "table": None, "player1": "w4_p3", "winner": -1},
            {
                "round": 3,
                "phase": 2,
                "match": "T2-1",
                "player1": "w4_p1",
                "player2": "w4_p4",
                "winner": "w4_p1",
            },
        ],
        "t_b1_custom": [
            {"round": 1, "phase": 1, "table": 1, "player1": "c1", "player2": "c2", "winner": "c1"},
        ],
        "t_b1_small": [
            {"round": 1, "phase": 1, "table": 1, "player1": "s1", "player2": "s2", "winner": "s1"},
        ],
    }

    source = InMemoryTournamentSource(
        tournaments=tournaments,
        standings=standings,
        pairings=pairings,
    )
    bronze_dir = work_dir / "bronze"
    collect_tournament_bronze(
        TournamentBronzeOptions(after="2026-09-01", before="2026-12-31"),
        source,
        bronze_dir,
        log=lambda _msg: None,
    )
    return run_dbt_build(
        cards_parquet,
        work_dir / "gold" / "analytics.duckdb",
        work_dir,
        bronze_tournaments_dir=bronze_dir,
    )


def _deck_entry(
    player: str,
    archetype_id: str | None,
    archetype_name: str | None,
    *,
    placing: int,
    pokemon: list[dict[str, Any]] | None = None,
    trainer: list[dict[str, Any]] | None = None,
    decklist_present: bool = True,
    is_multi_deck: bool = False,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "player": player,
        "name": player,
        "placing": placing,
        "record": {"wins": 1, "losses": 0, "ties": 0},
        "deck": (
            {"id": archetype_id, "name": archetype_name}
            if archetype_id is not None
            else None
        ),
        "decklist": (
            {"pokemon": pokemon or [], "trainer": trainer or []}
            if decklist_present
            else None
        ),
    }
    if is_multi_deck:
        row["decks"] = [{"id": archetype_id or "multi", "name": archetype_name or "Multi"}]
    return row


def _repeat_matches(
    *,
    start_round: int,
    player1: str,
    player2: str,
    p1_wins: int,
    p2_wins: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    round_num = start_round
    for _ in range(p1_wins):
        rows.append(
            {
                "round": round_num,
                "phase": 1,
                "table": 1,
                "player1": player1,
                "player2": player2,
                "winner": player1,
            }
        )
        round_num += 1
    for _ in range(p2_wins):
        rows.append(
            {
                "round": round_num,
                "phase": 1,
                "table": 1,
                "player1": player1,
                "player2": player2,
                "winner": player2,
            }
        )
        round_num += 1
    return rows


def build_synthetic_deep_dive_gold_duckdb(work_dir: Path) -> Path:
    """Build a multi-era Gold DuckDB fixture for Consensus Decklist & Tech Card Lift tests."""
    cards = [
        # Alt-art pair for Pikachu ex (A1-96 and A1-259 -> same functional Card)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/96",
            set_id="A1",
            number="96",
            name="Pikachu ex",
            rarity="Four Diamond",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/259",
            set_id="A1",
            number="259",
            name="Pikachu ex",
            rarity="Two Star",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/104",
            set_id="A1",
            number="104",
            name="Zapdos ex",
            element="Lightning",
            stage="Basic",
            hp=130,
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/225",
            set_id="A1",
            number="225",
            name="Sabrina",
            card_type="trainer",
            trainer_type="Supporter",
            element="",
            stage="",
            hp=None,
            weakness="",
            retreat_cost=0,
            attacks=[],
            effect="Switch out your opponent's Active Pokemon to the Bench.",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/216",
            set_id="A1",
            number="216",
            name="Red Card",
            card_type="trainer",
            trainer_type="Item",
            element="",
            stage="",
            hp=None,
            weakness="",
            retreat_cost=0,
            attacks=[],
            effect="Your opponent shuffles their hand into their deck and draws 3 cards.",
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
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/C1/1",
            set_id="C1",
            number="1",
            name="Future Mon",
            element="Grass",
            stage="Basic",
            hp=100,
            set_name="Future Horizon",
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
        {
            "set_id": "C1",
            "name": "Future Horizon",
            "release_date": "2026-12-01",
            "card_count": 120,
        },
    ]
    cards_parquet = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        work_dir / "bronze" / "cards.parquet",
    )

    pika_reg = {"set": "A1", "number": "96", "name": "Pikachu ex", "count": 2}
    pika_reg_1 = {"set": "A1", "number": "96", "name": "Pikachu ex", "count": 1}
    pika_alt_1 = {"set": "A1", "number": "259", "name": "Pikachu ex", "count": 1}
    pika_alt_2 = {"set": "A1", "number": "259", "name": "Pikachu ex", "count": 2}
    zapdos_2 = {"set": "A1", "number": "104", "name": "Zapdos ex", "count": 2}
    darkrai_2 = {"set": "B1", "number": "10", "name": "Darkrai ex", "count": 2}
    sabrina_1 = {"set": "A1", "number": "225", "name": "Sabrina", "count": 1}
    sabrina_2 = {"set": "A1", "number": "225", "name": "Sabrina", "count": 2}
    red_card_1 = {"set": "A1", "number": "216", "name": "Red Card", "count": 1}

    tournaments: list[dict[str, Any]] = [
        {
            "id": "t_a1_std",
            "game": "POCKET",
            "name": "Era A1 Standard",
            "date": "2026-09-10T12:00:00.000Z",
            "format": "STANDARD",
            "players": 64,
            "organizerId": 1,
        },
        {
            "id": "t_b1_major",
            "game": "POCKET",
            "name": "Era B1 Major",
            "date": "2026-10-15T12:00:00.000Z",
            "format": "STANDARD",
            "players": 160,
            "organizerId": 2,
        },
        {
            "id": "t_b1_swiss",
            "game": "POCKET",
            "name": "Era B1 Swiss Only",
            "date": "2026-10-20T12:00:00.000Z",
            "format": None,
            "players": 72,
            "organizerId": 3,
        },
        {
            "id": "t_b1_custom",
            "game": "POCKET",
            "name": "Era B1 Custom",
            "date": "2026-10-16T12:00:00.000Z",
            "format": "CUSTOM",
            "players": 200,
            "organizerId": 4,
        },
        {
            "id": "t_b1_small",
            "game": "POCKET",
            "name": "Era B1 Small",
            "date": "2026-10-16T12:00:00.000Z",
            "format": None,
            "players": 24,
            "organizerId": 5,
        },
    ]

    standings: dict[str, list[dict[str, Any]]] = {
        "t_a1_std": [
            _deck_entry(
                "a1",
                "pikachu-ex",
                "Pikachu ex",
                placing=1,
                pokemon=[pika_reg],
                trainer=[sabrina_2],
            ),
            _deck_entry("a2", "darkrai-ex", "Darkrai ex", placing=2, pokemon=[darkrai_2]),
        ],
        "t_b1_major": [
            # 6 valid single-deck pikachu-ex entries
            # p1: alt-art split (1+1=2), Zapdos, 2x Sabrina, 1x Red Card is NOT on p1 (on p4)
            _deck_entry(
                "p1",
                "pikachu-ex",
                "Pikachu ex",
                placing=1,
                pokemon=[pika_reg_1, pika_alt_1, zapdos_2],
                trainer=[sabrina_2],
            ),
            _deck_entry(
                "p2",
                "pikachu-ex",
                "Pikachu ex",
                placing=2,
                pokemon=[pika_alt_2, zapdos_2],
                trainer=[sabrina_1],
            ),
            _deck_entry(
                "p3",
                "pikachu-ex",
                "Pikachu ex",
                placing=3,
                pokemon=[pika_reg, zapdos_2],
                trainer=[sabrina_1],
            ),
            _deck_entry(
                "p4",
                "pikachu-ex",
                "Pikachu ex",
                placing=5,
                pokemon=[pika_reg],
                trainer=[red_card_1],
            ),
            _deck_entry("p5", "pikachu-ex", "Pikachu ex", placing=6, pokemon=[pika_reg]),
            _deck_entry(
                "p6",
                "pikachu-ex",
                "Pikachu ex",
                placing=7,
                pokemon=[pika_reg],
                trainer=[sabrina_1],
            ),
            # Excluded from Consensus/Lift: no decklist & multi-deck (>2 copies)
            _deck_entry(
                "p_nodl",
                "pikachu-ex",
                "Pikachu ex",
                placing=8,
                decklist_present=False,
            ),
            _deck_entry(
                "p_multi",
                "pikachu-ex",
                "Pikachu ex",
                placing=9,
                pokemon=[{"set": "A1", "number": "96", "name": "Pikachu ex", "count": 4}],
                trainer=[red_card_1],
                is_multi_deck=True,
            ),
            # Opponents & second archetype (darkrai-ex)
            _deck_entry(
                "d1",
                "darkrai-ex",
                "Darkrai ex",
                placing=4,
                pokemon=[darkrai_2],
                trainer=[sabrina_1],
            ),
            _deck_entry("d2", "darkrai-ex", "Darkrai ex", placing=10, pokemon=[darkrai_2]),
            # Unclassified entry -> excluded from mart_archetype_consensus & mart_card_lift
            _deck_entry("u1", None, None, placing=11, pokemon=[pika_reg]),
        ],
        "t_b1_swiss": [
            _deck_entry(
                "ds1",
                "darkrai-ex",
                "Darkrai ex",
                placing=1,
                pokemon=[darkrai_2],
                trainer=[sabrina_1],
            ),
            _deck_entry("ds2", "darkrai-ex", "Darkrai ex", placing=2, pokemon=[darkrai_2]),
            _deck_entry("ds_opp", None, None, placing=3, pokemon=[pika_reg]),
        ],
        "t_b1_custom": [
            _deck_entry(
                "c1",
                "pikachu-ex",
                "Pikachu ex",
                placing=1,
                pokemon=[pika_reg],
                trainer=[red_card_1],
            ),
            _deck_entry("c2", "darkrai-ex", "Darkrai ex", placing=2, pokemon=[darkrai_2]),
        ],
        "t_b1_small": [
            _deck_entry(
                "s1",
                "pikachu-ex",
                "Pikachu ex",
                placing=1,
                pokemon=[pika_reg],
                trainer=[red_card_1],
            ),
            _deck_entry("s2", "darkrai-ex", "Darkrai ex", placing=2, pokemon=[darkrai_2]),
        ],
    }

    b1_major_matches: list[dict[str, Any]] = []
    # p1: 7W-2L in Swiss vs d1 + 1W-0L in Top Cut vs d1 -> 8W-2L non-mirror (10 decisive)
    b1_major_matches.extend(
        _repeat_matches(start_round=1, player1="p1", player2="d1", p1_wins=7, p2_wins=2)
    )
    # p2: 7W-2L in Swiss vs d1 + 1W-0L in Top Cut vs d1 -> 8W-2L non-mirror (10 decisive)
    b1_major_matches.extend(
        _repeat_matches(start_round=10, player1="p2", player2="d1", p1_wins=7, p2_wins=2)
    )
    # p3: 7W-2L in Swiss vs d2 + 1W-0L in Top Cut vs d1 -> 8W-2L non-mirror (10 decisive)
    b1_major_matches.extend(
        _repeat_matches(start_round=20, player1="p3", player2="d2", p1_wins=7, p2_wins=2)
    )
    # p4 (Red Card tech, small sample): 2W-0L vs d2 -> 100% Non-Mirror Win Rate on n=2
    b1_major_matches.extend(
        _repeat_matches(start_round=30, player1="p4", player2="d2", p1_wins=2, p2_wins=0)
    )
    # p5: 3W-12L vs d2 -> 15 decisive
    b1_major_matches.extend(
        _repeat_matches(start_round=40, player1="p5", player2="d2", p1_wins=3, p2_wins=12)
    )
    # p6: 4W-11L vs d2 -> 15 decisive
    b1_major_matches.extend(
        _repeat_matches(start_round=60, player1="p6", player2="d2", p1_wins=4, p2_wins=11)
    )
    # Noise checks: Mirror Match (p1 vs p2), Draw (p1 vs d1), Bye (p4) -> all excluded from lift
    b1_major_matches.extend(
        [
            {
                "round": 80,
                "phase": 1,
                "table": 1,
                "player1": "p1",
                "player2": "p2",
                "winner": "p1",
            },
            {
                "round": 81,
                "phase": 1,
                "table": 1,
                "player1": "p1",
                "player2": "d1",
                "winner": 0,
            },
            {"round": 82, "phase": 1, "table": None, "player1": "p4", "winner": -1},
            # Top Cut matches: p1, p2, p3, and d1 make Top Cut (p4, p5, p6, d2 do not)
            {
                "round": 90,
                "phase": 2,
                "match": "T4-1",
                "player1": "p1",
                "player2": "d1",
                "winner": "p1",
            },
            {
                "round": 91,
                "phase": 2,
                "match": "T4-2",
                "player1": "p2",
                "player2": "d1",
                "winner": "p2",
            },
            {
                "round": 92,
                "phase": 2,
                "match": "T4-3",
                "player1": "p3",
                "player2": "d1",
                "winner": "p3",
            },
        ]
    )

    pairings: dict[str, list[dict[str, Any]]] = {
        "t_a1_std": [
            {"round": 1, "phase": 1, "table": 1, "player1": "a1", "player2": "a2", "winner": "a1"},
        ],
        "t_b1_major": b1_major_matches,
        "t_b1_swiss": [
            {
                "round": 1,
                "phase": 1,
                "table": 1,
                "player1": "ds1",
                "player2": "ds_opp",
                "winner": "ds1",
            },
            {
                "round": 1,
                "phase": 1,
                "table": 2,
                "player1": "ds2",
                "player2": "ds_opp",
                "winner": "ds_opp",
            },
        ],
        "t_b1_custom": [
            {"round": 1, "phase": 1, "table": 1, "player1": "c1", "player2": "c2", "winner": "c1"},
        ],
        "t_b1_small": [
            {"round": 1, "phase": 1, "table": 1, "player1": "s1", "player2": "s2", "winner": "s1"},
        ],
    }

    source = InMemoryTournamentSource(
        tournaments=tournaments,
        standings=standings,
        pairings=pairings,
    )
    bronze_dir = work_dir / "bronze"
    collect_tournament_bronze(
        TournamentBronzeOptions(after="2026-09-01", before="2026-12-31"),
        source,
        bronze_dir,
        log=lambda _msg: None,
    )
    return run_dbt_build(
        cards_parquet,
        work_dir / "gold" / "analytics.duckdb",
        work_dir,
        bronze_tournaments_dir=bronze_dir,
    )


def build_synthetic_diagnosis_gold_duckdb(work_dir: Path) -> Path:
    """Build a multi-era Gold DuckDB fixture for stateless deck diagnosis seam tests.

    Covers:
    - Alt-art Card Print pair (A1-96 & A1-259 -> same functional Card: Pikachu ex)
    - Same Card Name across distinct functional Cards (A1-94 & A2-50 -> both named Pikachu)
    - Non-Basic Stage 1 Pokemon (A1-95 Raichu) and 11 Trainer cards for full 20-card decks
    - Multiple Archetypes with core vs flex/tech adoption rates & calibrated matchups
    - A zero-matchup Archetype ('snorlax-stall') to exercise low/unknown sample reporting
    """
    trainers = [
        ("A1", "225", "Sabrina", "Supporter"),
        ("A1", "216", "Red Card", "Item"),
        ("P-A", "7", "Professor's Research", "Supporter"),
        ("P-A", "5", "Poke Ball", "Item"),
        ("A1", "223", "Giovanni", "Supporter"),
        ("P-A", "1", "Potion", "Item"),
        ("P-A", "2", "X Speed", "Item"),
        ("A2", "150", "Cyrus", "Supporter"),
        ("A1a", "68", "Leaf", "Supporter"),
        ("A2", "147", "Giant Cape", "Pokemon Tool"),
        ("A2", "148", "Rocky Helmet", "Pokemon Tool"),
    ]
    cards: list[CardSchema] = [
        # Alt-art pair -> same Card (Pikachu ex)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/96",
            set_id="A1",
            number="96",
            name="Pikachu ex",
            element="Lightning",
            stage="Basic",
            hp=120,
            rarity="Four Diamond",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/259",
            set_id="A1",
            number="259",
            name="Pikachu ex",
            element="Lightning",
            stage="Basic",
            hp=120,
            rarity="Two Star",
            set_name="Genetic Apex",
        ),
        # Cross-set reprint -> same functional Card (Pikachu ex in A2)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A2/96",
            set_id="A2",
            number="96",
            name="Pikachu ex",
            element="Lightning",
            stage="Basic",
            hp=120,
            rarity="Four Diamond",
            set_name="Space-Time Smackdown",
        ),
        # Same Card Name ("Pikachu") across TWO distinct functional Cards (60 HP vs 70 HP)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/94",
            set_id="A1",
            number="94",
            name="Pikachu",
            element="Lightning",
            stage="Basic",
            hp=60,
            rarity="One Diamond",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A2/50",
            set_id="A2",
            number="50",
            name="Pikachu",
            element="Lightning",
            stage="Basic",
            hp=70,
            rarity="One Diamond",
            set_name="Space-Time Smackdown",
        ),
        # Stage 1 non-Basic Pokemon
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/95",
            set_id="A1",
            number="95",
            name="Raichu",
            element="Lightning",
            stage="Stage 1",
            evolves_from="Pikachu",
            hp=100,
            rarity="Three Diamond",
            set_name="Genetic Apex",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/104",
            set_id="A1",
            number="104",
            name="Zapdos ex",
            element="Lightning",
            stage="Basic",
            hp=130,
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
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/11",
            set_id="B1",
            number="11",
            name="Weavile ex",
            element="Darkness",
            stage="Stage 1",
            evolves_from="Sneasel",
            hp=140,
            set_name="Shining Horizon",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/20",
            set_id="B1",
            number="20",
            name="Charizard ex",
            element="Fire",
            stage="Stage 2",
            evolves_from="Charmeleon",
            hp=180,
            set_name="Shining Horizon",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/21",
            set_id="B1",
            number="21",
            name="Moltres ex",
            element="Fire",
            stage="Basic",
            hp=140,
            set_name="Shining Horizon",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/B1/30",
            set_id="B1",
            number="30",
            name="Snorlax",
            element="Colorless",
            stage="Basic",
            hp=150,
            set_name="Shining Horizon",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/C1/1",
            set_id="C1",
            number="1",
            name="Future Mon",
            element="Grass",
            stage="Basic",
            hp=100,
            set_name="Future Horizon",
        ),
    ]
    set_name_map = {
        "A1": "Genetic Apex",
        "A1a": "Mythical Island",
        "A2": "Space-Time Smackdown",
        "P-A": "Promo-A",
    }
    for set_id, number, name, trainer_type in trainers:
        cards.append(
            make_test_card(
                url=f"https://pocket.limitlesstcg.com/cards/{set_id}/{number}",
                set_id=set_id,
                number=number,
                name=name,
                card_type="trainer",
                trainer_type=trainer_type,
                element="",
                stage="",
                hp=None,
                weakness="",
                retreat_cost=0,
                attacks=[],
                effect=f"Effect of {name}.",
                rarity="Two Diamond",
                set_name=set_name_map[set_id],
            )
        )

    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2026-09-01", "card_count": 286},
        {"set_id": "P-A", "name": "Promo-A", "release_date": "", "card_count": 50},
        {
            "set_id": "A1a",
            "name": "Mythical Island",
            "release_date": "2026-09-15",
            "card_count": 86,
        },
        {
            "set_id": "A2",
            "name": "Space-Time Smackdown",
            "release_date": "2026-09-20",
            "card_count": 207,
        },
        {
            "set_id": "B1",
            "name": "Shining Horizon",
            "release_date": "2026-10-01",
            "card_count": 150,
        },
        {
            "set_id": "C1",
            "name": "Future Horizon",
            "release_date": "2026-12-01",
            "card_count": 120,
        },
    ]
    cards_parquet = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        work_dir / "bronze" / "cards.parquet",
    )

    def _c(set_id: str, number: str, name: str, count: int) -> dict[str, Any]:
        return {"set": set_id, "number": number, "name": name, "count": count}

    shared_trainers = [
        _c("P-A", "7", "Professor's Research", 2),
        _c("P-A", "5", "Poke Ball", 2),
        _c("A1", "225", "Sabrina", 2),
        _c("P-A", "2", "X Speed", 2),
        _c("A2", "150", "Cyrus", 2),
        _c("A1", "223", "Giovanni", 2),
    ]
    pika_core_pokemon = [
        _c("A1", "96", "Pikachu ex", 2),
        _c("A1", "104", "Zapdos ex", 2),
        _c("A1", "94", "Pikachu", 2),
        _c("A1", "95", "Raichu", 2),
    ]
    # 5 major + 1 std = 6 pikachu-ex entries; only 1/6 runs Red Card (16.7% tech)
    pika_entries = [
        _deck_entry(
            f"p{i}",
            "pikachu-ex",
            "Pikachu ex",
            placing=i,
            pokemon=(
                [_c("A1", "259", "Pikachu ex", 2), *pika_core_pokemon[1:]]
                if i == 1
                else pika_core_pokemon
            ),
            trainer=(
                [*shared_trainers[:-1], _c("A1", "216", "Red Card", 2)]
                if i == 5
                else shared_trainers
            ),
        )
        for i in range(1, 6)
    ]

    darkrai_pokemon = [
        _c("B1", "10", "Darkrai ex", 2),
        _c("B1", "11", "Weavile ex", 2),
    ]
    darkrai_trainers = [
        *shared_trainers,
        _c("A2", "147", "Giant Cape", 2),
        _c("A2", "148", "Rocky Helmet", 2),
    ]
    darkrai_entries = [
        _deck_entry(
            f"d{i}",
            "darkrai-ex",
            "Darkrai ex",
            placing=5 + i,
            pokemon=darkrai_pokemon,
            trainer=darkrai_trainers,
        )
        for i in range(1, 5)
    ]

    charizard_pokemon = [
        _c("B1", "20", "Charizard ex", 2),
        _c("B1", "21", "Moltres ex", 2),
    ]
    charizard_trainers = [
        *shared_trainers,
        _c("A1a", "68", "Leaf", 2),
        _c("P-A", "1", "Potion", 2),
    ]
    charizard_entries = [
        _deck_entry(
            f"z{i}",
            "charizard-ex",
            "Charizard ex",
            placing=9 + i,
            pokemon=charizard_pokemon,
            trainer=charizard_trainers,
        )
        for i in range(1, 4)
    ]

    # Archetype with Consensus Decklist (20 cards) but ZERO non-mirror matches
    lonely_entry = _deck_entry(
        "l1",
        "snorlax-stall",
        "Snorlax Stall",
        placing=15,
        pokemon=[_c("B1", "30", "Snorlax", 2)],
        trainer=[
            _c("P-A", "1", "Potion", 2),
            _c("A1a", "68", "Leaf", 2),
            _c("A2", "147", "Giant Cape", 2),
            _c("A2", "148", "Rocky Helmet", 2),
            _c("A1", "216", "Red Card", 2),
            _c("P-A", "7", "Professor's Research", 2),
            _c("P-A", "5", "Poke Ball", 2),
            _c("A1", "225", "Sabrina", 2),
            _c("P-A", "2", "X Speed", 2),
        ],
    )

    tournaments: list[dict[str, Any]] = [
        {
            "id": "t_b1_major",
            "game": "POCKET",
            "name": "B1 Major Diagnosis Fixture",
            "date": "2026-10-15T12:00:00.000Z",
            "format": "STANDARD",
            "players": 160,
            "organizerId": 1,
        },
        {
            "id": "t_b1_std",
            "game": "POCKET",
            "name": "B1 Standard Diagnosis Fixture",
            "date": "2026-10-20T12:00:00.000Z",
            "format": "STANDARD",
            "players": 64,
            "organizerId": 2,
        },
    ]

    standings: dict[str, list[dict[str, Any]]] = {
        "t_b1_major": [*pika_entries, *darkrai_entries, *charizard_entries, lonely_entry],
        "t_b1_std": [
            _deck_entry(
                "sp1",
                "pikachu-ex",
                "Pikachu ex",
                placing=1,
                pokemon=pika_core_pokemon,
                trainer=shared_trainers,
            ),
            _deck_entry(
                "sd1",
                "darkrai-ex",
                "Darkrai ex",
                placing=2,
                pokemon=darkrai_pokemon,
                trainer=darkrai_trainers,
            ),
        ],
    }

    major_matches: list[dict[str, Any]] = []
    # pikachu-ex vs charizard-ex: 18W-2L (strongly favorable) + 1 draw
    major_matches.extend(
        _repeat_matches(start_round=1, player1="p1", player2="z1", p1_wins=18, p2_wins=2)
    )
    major_matches.append(
        {"round": 25, "phase": 1, "table": 1, "player1": "p1", "player2": "z1", "winner": 0}
    )
    # pikachu-ex vs darkrai-ex: 3W-17L (strongly unfavorable)
    major_matches.extend(
        _repeat_matches(start_round=30, player1="p2", player2="d1", p1_wins=3, p2_wins=17)
    )
    # darkrai-ex vs charizard-ex: 10W-10L
    major_matches.extend(
        _repeat_matches(start_round=60, player1="d2", player2="z2", p1_wins=10, p2_wins=10)
    )
    # pikachu-ex mirror: 5 matches (excluded from Non-Mirror Win Rate & best/worst)
    major_matches.extend(
        _repeat_matches(start_round=90, player1="p1", player2="p2", p1_wins=3, p2_wins=2)
    )

    std_matches = _repeat_matches(start_round=1, player1="sp1", player2="sd1", p1_wins=6, p2_wins=4)

    source = InMemoryTournamentSource(
        tournaments=tournaments,
        standings=standings,
        pairings={"t_b1_major": major_matches, "t_b1_std": std_matches},
    )
    bronze_dir = work_dir / "bronze"
    collect_tournament_bronze(
        TournamentBronzeOptions(after="2026-09-01", before="2026-12-31"),
        source,
        bronze_dir,
        log=lambda _msg: None,
    )
    return run_dbt_build(
        cards_parquet,
        work_dir / "gold" / "analytics.duckdb",
        work_dir,
        bronze_tournaments_dir=bronze_dir,
    )
