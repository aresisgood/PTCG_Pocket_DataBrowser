"""Seam tests for Streamlit app skeleton and Card Browser page via AppTest."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from project_config import ROOT
from scraper.bronze_cards import build_bronze_cards_frame, write_bronze_cards_parquet
from scraper.models import CardSchema
from tests.dbt_helpers import make_test_card, run_dbt_build

APP_MAIN = ROOT / "app" / "main.py"


@pytest.fixture(scope="module")
def browser_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a synthetic Gold DuckDB with 14 distinct Cards (incl. multi-print Pikachu ex)."""
    work_dir = tmp_path_factory.mktemp("streamlit_browser_gold")
    thunderbolt = [
        {
            "cost": ["L", "L", "L"],
            "name": "Thunderbolt",
            "damage": "150",
            "effect": "Discard all Energy from this Pokemon.",
        }
    ]
    cards: list[CardSchema] = [
        # Multi-print Card 1: Pikachu ex (Circle Circuit) with 2 prints in A1
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/1",
            set_id="A1",
            number="1",
            rarity="Four Diamond",
            pack="Pikachu",
            illustrator="Artist Base",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A1/259",
            set_id="A1",
            number="259",
            rarity="Two Star",
            pack="Pikachu",
            illustrator="Artist AltArt",
        ),
        # Multi-print Card 2: Pikachu ex (Thunderbolt) in A2b + P-B
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/A2b/22",
            set_id="A2b",
            number="22",
            attacks=thunderbolt,
            rarity="Four Diamond",
            pack="Shining",
            set_name="Shining Revelry",
            illustrator="Artist Thunder",
        ),
        make_test_card(
            url="https://pocket.limitlesstcg.com/cards/P-B/103",
            set_id="P-B",
            number="103",
            attacks=thunderbolt,
            rarity="",
            pack="Missions",
            set_name="Promo-B",
            illustrator="Artist Promo",
        ),
    ]
    # Add 12 more distinct Cards (total 14 distinct Cards -> 2 pages at default page_size=12)
    for idx in range(2, 14):
        cards.append(
            make_test_card(
                url=f"https://pocket.limitlesstcg.com/cards/A1/{idx}",
                set_id="A1",
                number=str(idx),
                name=f"Filler Mon {idx:02d}",
                element="Grass" if idx % 2 == 0 else "Fire",
                hp=60 + idx * 5,
                attacks=[{"cost": ["C"], "name": f"Strike {idx}", "damage": "20", "effect": ""}],
                rarity="One Diamond",
                pack="Mewtwo",
                illustrator=f"Illustrator {idx}",
            )
        )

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


def _all_text(at: AppTest) -> str:
    parts: list[str] = []
    for collection in (at.title, at.header, at.subheader, at.markdown, at.caption, at.info):
        parts.extend(str(item.value) for item in collection)
    return "\n".join(parts)


def test_card_browser_renders_paginates_filters_and_switches_card_prints(
    browser_gold_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(browser_gold_duckdb))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/card_browser.py").run()

    assert not at.exception
    initial_text = _all_text(at)
    assert "14" in initial_text
    assert "第 1 / 2 頁" in initial_text
    assert "Pikachu ex" in initial_text

    # Paginate to page 2 and verify later card appears, then return to page 1
    at.button(key="card_next_page").click().run()
    assert not at.exception
    page2_text = _all_text(at)
    assert "第 2 / 2 頁" in page2_text
    assert "Filler Mon 13" in page2_text

    at.button(key="card_prev_page").click().run()
    assert not at.exception
    assert "第 1 / 2 頁" in _all_text(at)

    # Filter by print-level facets (set + rarity) -> finds Circle Circuit Pikachu ex (2 prints)
    at.selectbox(key="card_set_id").select("A1").run()
    at.selectbox(key="card_rarity").select("Two Star").run()
    assert not at.exception
    facet_text = _all_text(at)
    assert "共 1 張 Card（第 1 / 1 頁）" in facet_text
    assert len(at.selectbox(key="selected_print_id").options) == 2
    assert at.selectbox(key="selected_print_id").options[0].startswith("A1-1")
    assert at.selectbox(key="selected_print_id").options[1].startswith("A1-259")

    # Reset facet filters and filter by full-text search -> isolates Thunderbolt Pikachu ex
    at.selectbox(key="card_set_id").select("全部").run()
    at.selectbox(key="card_rarity").select("全部").run()
    at.text_input(key="card_query").set_value("Thunderbolt").run()
    assert not at.exception
    filtered_text = _all_text(at)
    assert "第 1 / 1 頁" in filtered_text
    assert "Pikachu ex" in filtered_text
    assert "Filler Mon" not in filtered_text

    # Verify the Card Print switcher exposes both A2b-22 and P-B-103 and updates on switch
    print_selector = at.selectbox(key="selected_print_id")
    assert len(print_selector.options) == 2
    assert print_selector.options[0].startswith("A2b-22")
    assert print_selector.options[1].startswith("P-B-103")
    assert "Artist Thunder" in filtered_text

    print_selector.select("P-B-103").run()
    assert not at.exception
    switched_text = _all_text(at)
    assert "Artist Promo" in switched_text
    assert "Promo-B" in switched_text

    # Filter with no matches renders graceful empty state
    at.text_input(key="card_query").set_value("NoSuchCardExistsXYZ").run()
    assert not at.exception
    assert len(at.info) >= 1
    assert "查無符合條件" in str(at.info[0].value)


def test_card_browser_handles_missing_duckdb_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/card_browser.py").run()

    assert not at.exception
    assert len(at.error) >= 1
