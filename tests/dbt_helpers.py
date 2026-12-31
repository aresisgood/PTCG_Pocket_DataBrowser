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
