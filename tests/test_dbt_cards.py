"""Seam tests for Bronze Parquet -> dbt-duckdb -> Gold DuckDB card & Format Era models."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb

from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from tests.dbt_helpers import make_test_card, run_dbt_build


def _synthetic_bronze_cards(tmp_path: Path) -> Path:
    thunderbolt = [
        {
            "cost": ["L", "L", "L"],
            "name": "Thunderbolt",
            "damage": "150",
            "effect": "Discard all Energy from this Pokemon.",
        }
    ]
    cards = [
        # Card A: Pikachu ex (Circle Circuit) - base print + alt-art print
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/96",
            set_id="A1",
            number="96",
            rarity="Four Diamond",
            pack="Pikachu",
            illustrator="Artist A",
            image_url="https://example.com/A1_96.webp",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/259",
            set_id="A1",
            number="259",
            rarity="Two Star",
            pack="Pikachu",
            illustrator="Artist B",
            image_url="https://example.com/A1_259.webp",
        ),
        # Card B: Pikachu ex (Thunderbolt) - same Card Name, different attacks;
        # reprinted across A2b (2 prints) and P-B promo (undated)
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A2b/22",
            set_id="A2b",
            number="22",
            attacks=thunderbolt,
            rarity="Four Diamond",
            pack="Shining",
            set_name="Shining Revelry",
            image_url="https://example.com/A2b_22.webp",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A2b/82",
            set_id="A2b",
            number="82",
            attacks=thunderbolt,
            rarity="Two Star",
            pack="Shining",
            set_name="Shining Revelry",
            image_url="https://example.com/A2b_82.webp",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/P-B/103",
            set_id="P-B",
            number="103",
            attacks=thunderbolt,
            rarity="",
            pack="Missions",
            set_name="Promo-B",
            image_url="https://example.com/PB_103.webp",
        ),
        # Card C: Pikachu ex with higher HP -> same Card Name, distinct Card
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/C1/43",
            set_id="C1",
            number="43",
            hp=130,
            attacks=thunderbolt,
            rarity="Four Diamond",
            pack="Fusion",
            set_name="Dual Fusion",
            image_url="https://example.com/C1_43.webp",
        ),
        # Card D: Trainer card in same-day secondary set SP1 -> tests trainer + same-date era
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/SP1/5",
            set_id="SP1",
            number="5",
            name="Professor's Research",
            card_type="trainer",
            trainer_type="Supporter",
            element="",
            stage="",
            hp=None,
            weakness="",
            retreat_cost=0,
            attacks=[],
            effect="Draw 2 cards.",
            rarity="Two Diamond",
            pack="",
            set_name="First Partners",
            image_url="https://example.com/SP1_5.webp",
        ),
    ]
    sets = [
        {"set_id": "A1", "name": "Genetic Apex", "release_date": "2024-10-30", "card_count": 286},
        {
            "set_id": "A2b",
            "name": "Shining Revelry",
            "release_date": "2025-03-27",
            "card_count": 111,
        },
        {"set_id": "C1", "name": "Dual Fusion", "release_date": "2026-10-29", "card_count": 217},
        {
            "set_id": "SP1",
            "name": "First Partners",
            "release_date": "2026-10-29",
            "card_count": 30,
        },
        {"set_id": "P-B", "name": "Promo-B", "release_date": "", "card_count": 103},
    ]
    frame = build_bronze_cards_frame(cards, sets=sets)
    parquet_path = tmp_path / "bronze" / "cards.parquet"
    return write_bronze_cards_parquet(frame, parquet_path)


def test_dbt_build_models_card_prints_deduped_cards_and_format_eras(tmp_path: Path) -> None:
    bronze_parquet = _synthetic_bronze_cards(tmp_path)
    duckdb_path = run_dbt_build(bronze_parquet, tmp_path / "gold" / "analytics.duckdb", tmp_path)

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        print_rows = con.execute(
            """
            SELECT print_id, card_id, card_name, set_id, rarity, format_era_id, is_canonical_print
            FROM dim_card_print
            ORDER BY print_id
            """
        ).fetchall()
        card_rows = con.execute(
            """
            SELECT card_id, card_name, card_type, hp, print_count, canonical_print_id
            FROM dim_card
            ORDER BY card_name, canonical_print_id
            """
        ).fetchall()
        era_rows = con.execute(
            """
            SELECT format_era_id, era_name, era_order, era_start_date, era_end_date,
                   is_current_era, set_ids
            FROM dim_format_era
            ORDER BY era_order
            """
        ).fetchall()

    # 7 Card Prints collapse into 4 distinct functional Cards
    assert len(print_rows) == 7
    assert len(card_rows) == 4

    prints_by_id = {row[0]: row for row in print_rows}
    # Alt-art A1-96 and A1-259 merge into one Card
    assert prints_by_id["A1-96"][1] == prints_by_id["A1-259"][1]
    assert prints_by_id["A1-96"][6] is True
    assert prints_by_id["A1-259"][6] is False

    # Thunderbolt A2b-22, A2b-82, and promo P-B-103 merge into one Card
    assert prints_by_id["A2b-22"][1] == prints_by_id["A2b-82"][1] == prints_by_id["P-B-103"][1]
    assert prints_by_id["A2b-22"][6] is True
    assert prints_by_id["P-B-103"][5] is None  # undated promo has no Format Era

    # Same Card Name with different attacks or HP stay distinct Cards
    pikachu_card_ids = {
        prints_by_id["A1-96"][1],
        prints_by_id["A2b-22"][1],
        prints_by_id["C1-43"][1],
    }
    assert len(pikachu_card_ids) == 3
    pikachu_cards = [row for row in card_rows if row[1] == "Pikachu ex"]
    assert len(pikachu_cards) == 3
    assert sorted(row[4] for row in pikachu_cards) == [1, 2, 3]

    # Trainer card preserves null HP and card_type='trainer'
    trainer = next(row for row in card_rows if row[1] == "Professor's Research")
    assert trainer[2] == "trainer"
    assert trainer[3] is None
    assert trainer[4] == 1

    # Format Era: 3 non-overlapping eras (C1 & SP1 share 2026-10-29; P-B excluded)
    assert era_rows == [
        ("A1", "Genetic Apex", 1, date(2024, 10, 30), date(2025, 3, 26), False, "A1"),
        ("A2b", "Shining Revelry", 2, date(2025, 3, 27), date(2026, 10, 28), False, "A2b"),
        ("C1", "Dual Fusion", 3, date(2026, 10, 29), None, True, "C1,SP1"),
    ]
    assert prints_by_id["C1-43"][5] == "C1"
    assert prints_by_id["SP1-5"][5] == "C1"
