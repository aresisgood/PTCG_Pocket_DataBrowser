"""Pandera schema validation and atomic write tests for Bronze Card Print Parquet."""

from __future__ import annotations

import pandas as pd
import pytest

from scraper import bronze_cards
from scraper.bronze_cards import (
    BronzeCardValidationError,
    build_bronze_cards_frame,
    normalize_release_date,
    write_bronze_cards_parquet,
)
from scraper.models import CardSchema


def _valid_card(**overrides: object) -> CardSchema:
    data: dict[str, object] = {
        "url": "https://pocket.limitlesstcg.com/cards/A1/1",
        "set_id": "A1",
        "number": "1",
        "name": "Bulbasaur",
        "card_type": "pokemon",
        "element": "Grass",
        "stage": "Basic",
        "hp": 70,
        "weakness": "Fire",
        "retreat_cost": 1,
        "attacks": [{"cost": ["G", "C"], "name": "Vine Whip", "damage": "40", "effect": ""}],
        "rarity": "One Diamond",
        "pack": "Mewtwo",
        "set_name": "Genetic Apex",
    }
    data.update(overrides)
    return CardSchema.from_dict(data)


def test_normalize_release_date_handles_limitless_iso_and_blank():
    assert normalize_release_date("30 Oct 24") == "2024-10-30"
    assert normalize_release_date("2024-10-30") == "2024-10-30"
    assert normalize_release_date("") is None
    assert normalize_release_date("   ") is None
    assert normalize_release_date(None) is None


def test_normalize_release_date_rejects_unparseable_date():
    with pytest.raises(BronzeCardValidationError, match="unrecognized"):
        normalize_release_date("Oct 30, 2024")


def test_build_bronze_frame_accepts_promo_without_release_date():
    card = _valid_card(
        url="https://pocket.limitlesstcg.com/cards/P-A/1",
        set_id="P-A",
        number="1",
        name="Potion",
        card_type="trainer",
        trainer_type="Item",
        element="",
        stage="",
        hp=None,
        weakness="",
        retreat_cost=0,
        attacks=[],
        set_name="Promo-A",
    )
    frame = build_bronze_cards_frame(
        [card],
        sets=[{"set_id": "P-A", "name": "Promo-A", "release_date": "", "card_count": 117}],
    )
    assert len(frame) == 1
    assert pd.isna(frame.loc[0, "set_release_date"])
    assert pd.isna(frame.loc[0, "hp"])
    assert frame.loc[0, "set_card_count"] == 117


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"set_id": ""},
        {"url": ""},
        {"number": "1a"},
        {"card_type": "energy"},
        {"hp": 0},
        {"hp": 999},
        {"hp": "70"},
        {"retreat_cost": -1},
        {"retreat_cost": 11},
        {"retreat_cost": True},
        {"retreat_cost": None},
    ],
)
def test_build_bronze_frame_rejects_invalid_card_values(overrides):
    with pytest.raises(BronzeCardValidationError):
        build_bronze_cards_frame([_valid_card(**overrides)])


def test_build_bronze_frame_rejects_empty_catalog():
    with pytest.raises(BronzeCardValidationError):
        build_bronze_cards_frame([])


def test_build_bronze_frame_rejects_duplicate_set_id_and_number():
    first = _valid_card(url="https://pocket.limitlesstcg.com/cards/A1/1")
    second = _valid_card(url="https://pocket.limitlesstcg.com/cards/A1/1-dup")
    with pytest.raises(BronzeCardValidationError):
        build_bronze_cards_frame([first, second])


def test_write_bronze_parquet_rejects_unexpected_columns_without_creating_file(tmp_path):
    frame = build_bronze_cards_frame([_valid_card()])
    frame["unexpected_col"] = "bad"
    target = tmp_path / "bronze" / "cards.parquet"

    with pytest.raises(BronzeCardValidationError):
        write_bronze_cards_parquet(frame, target)

    assert not target.exists()
    assert not target.with_name(f"{target.name}.tmp").exists()


def test_write_bronze_parquet_cleans_up_tmp_and_preserves_existing_on_replace_error(
    tmp_path, monkeypatch
):
    target = tmp_path / "bronze" / "cards.parquet"
    original = build_bronze_cards_frame([_valid_card(name="Original")])
    write_bronze_cards_parquet(original, target)

    def failing_replace(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(bronze_cards.os, "replace", failing_replace)

    updated = build_bronze_cards_frame([_valid_card(name="Updated")])
    with pytest.raises(OSError, match="disk full"):
        write_bronze_cards_parquet(updated, target)

    assert not target.with_name(f"{target.name}.tmp").exists()
    preserved = pd.read_parquet(target)
    assert preserved["name"].tolist() == ["Original"]
