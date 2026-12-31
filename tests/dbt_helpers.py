"""Shared synthetic Bronze card fixtures and dbt build runner for seam tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from project_config import DBT_PROJECT_DIR
from scraper.models import CardSchema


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


def run_dbt_build(bronze_parquet: Path, duckdb_path: Path, work_dir: Path) -> Path:
    """Run dbt build against a synthetic Bronze Parquet file into a temporary DuckDB."""
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    dbt_exe = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    env = os.environ.copy()
    env["PTCG_BRONZE_CARDS_PARQUET"] = bronze_parquet.as_posix()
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
