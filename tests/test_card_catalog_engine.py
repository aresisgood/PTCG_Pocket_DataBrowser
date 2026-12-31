"""Seam tests for AnalysisEngine Gold DuckDB paginated card search and Card Print lookup."""

from __future__ import annotations

from pathlib import Path

import pytest

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    CardSearchQuery,
)
from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from tests.dbt_helpers import make_test_card, run_dbt_build


@pytest.fixture(scope="module")
def gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work_dir = tmp_path_factory.mktemp("card_catalog_gold")
    thunderbolt = [
        {
            "cost": ["L", "L", "L"],
            "name": "Thunderbolt",
            "damage": "150",
            "effect": "Discard all Energy from this Pokemon.",
        }
    ]
    cards = [
        # 1. Pikachu ex (Circle Circuit) - 2 prints in A1 (Four Diamond + Two Star)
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
        # 2. Pikachu ex (Thunderbolt) - 2 prints across A2b and P-B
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
            url="https://pocket.limitlesstcg.com/cards/P-B/103",
            set_id="P-B",
            number="103",
            attacks=thunderbolt,
            rarity="",
            pack="Missions",
            set_name="Promo-B",
            image_url="https://example.com/PB_103.webp",
        ),
        # 3. Gardevoir (Psychic, ability text) in A1 Mewtwo pack
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/132",
            set_id="A1",
            number="132",
            name="Gardevoir",
            element="Psychic",
            stage="Stage 2",
            evolves_from="Kirlia",
            hp=110,
            weakness="Darkness",
            retreat_cost=2,
            ability_name="Psy Shadow",
            ability_text="Take a Psychic Energy from your Energy Zone.",
            attacks=[{"cost": ["P", "P", "C"], "name": "Psyshot", "damage": "60", "effect": ""}],
            rarity="Three Diamond",
            pack="Mewtwo",
            image_url="https://example.com/A1_132.webp",
        ),
        # 4. Professor's Research (Trainer) in A1
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/222",
            set_id="A1",
            number="222",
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
            pack="Charizard",
            image_url="https://example.com/A1_222.webp",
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
        {"set_id": "P-B", "name": "Promo-B", "release_date": "", "card_count": 103},
    ]
    bronze = write_bronze_cards_parquet(
        build_bronze_cards_frame(cards, sets=sets),
        work_dir / "bronze" / "cards.parquet",
    )
    return run_dbt_build(bronze, work_dir / "gold" / "analytics.duckdb", work_dir)


def test_search_cards_paginates_deduplicated_cards_deterministically(gold_duckdb: Path) -> None:
    engine = AnalysisEngine.from_duckdb(gold_duckdb)

    page1 = engine.search_cards(CardSearchQuery(page=1, page_size=2))
    page2 = engine.search_cards(CardSearchQuery(page=2, page_size=2))

    assert page1.total_count == 4
    assert page1.total_pages == 2
    assert len(page1.items) == 2
    assert len(page2.items) == 2
    ids_p1 = {card.card_id for card in page1.items}
    ids_p2 = {card.card_id for card in page2.items}
    assert ids_p1.isdisjoint(ids_p2)
    assert len(ids_p1 | ids_p2) == 4


def test_search_cards_filters_by_fulltext_and_multiple_facets(gold_duckdb: Path) -> None:
    engine = AnalysisEngine.from_duckdb(gold_duckdb)

    # Full-text matches ability text
    by_ability = engine.search_cards(CardSearchQuery(query="energy zone"))
    assert [c.card_name for c in by_ability.items] == ["Gardevoir"]

    # Full-text matches attack effect without matching JSON key names like "cost"
    by_attack = engine.search_cards(CardSearchQuery(query="discard all energy"))
    assert len(by_attack.items) == 1
    assert by_attack.items[0].card_name == "Pikachu ex"
    assert by_attack.items[0].canonical_print_id == "A2b-22"

    by_json_key = engine.search_cards(CardSearchQuery(query="cost"))
    assert by_json_key.total_count == 0

    # Full-text matches trainer effect + card_type filter
    by_trainer = engine.search_cards(CardSearchQuery(query="draw 2", card_type="trainer"))
    assert [c.card_name for c in by_trainer.items] == ["Professor's Research"]

    # Print-level facets (set_id + rarity + pack) must match the same Card Print
    alt_art = engine.search_cards(
        CardSearchQuery(set_id="A1", element="Lightning", rarity="Two Star", pack="Pikachu")
    )
    assert len(alt_art.items) == 1
    assert alt_art.items[0].canonical_print_id == "A1-96"
    assert alt_art.items[0].print_count == 2

    impossible_combo = engine.search_cards(CardSearchQuery(set_id="A2b", rarity="Two Star"))
    assert impossible_combo.total_count == 0
    assert impossible_combo.items == ()
    assert impossible_combo.total_pages == 0


def test_get_card_detail_returns_all_prints_for_card_and_none_for_unknown(
    gold_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(gold_duckdb)
    page = engine.search_cards(CardSearchQuery(query="Thunderbolt"))
    assert len(page.items) == 1
    card_id = page.items[0].card_id

    detail = engine.get_card_detail(card_id)

    assert detail is not None
    assert detail.card.card_name == "Pikachu ex"
    assert detail.card.attacks[0].name == "Thunderbolt"
    assert detail.card.attacks[0].cost == ("L", "L", "L")
    assert [p.print_id for p in detail.prints] == ["A2b-22", "P-B-103"]
    assert detail.prints[0].is_canonical_print is True
    assert detail.prints[1].format_era_id is None
    assert engine.get_card_detail("nonexistent-card-id") is None


def test_card_filter_options_reads_distinct_facets_from_duckdb(gold_duckdb: Path) -> None:
    engine = AnalysisEngine.from_duckdb(gold_duckdb)

    options = engine.card_filter_options()

    assert [s.set_id for s in options.sets] == ["A1", "A2b", "P-B"]
    assert options.card_types == ("pokemon", "trainer")
    assert options.elements == ("Lightning", "Psychic")
    assert options.rarities == ("Four Diamond", "Three Diamond", "Two Diamond", "Two Star")
    assert options.packs == ("Charizard", "Mewtwo", "Missions", "Pikachu", "Shining")


def test_missing_or_invalid_duckdb_raises_artifact_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.duckdb"
    with pytest.raises(AnalysisArtifactError):
        AnalysisEngine.from_duckdb(missing)

    with pytest.raises(ValueError):
        CardSearchQuery(page=0)
    with pytest.raises(ValueError):
        CardSearchQuery(page_size=0)
