"""Bronze Card Print Parquet schema validation and atomic writer."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaError, SchemaErrors

from .models import CardSchema

BRONZE_CARDS_RELATIVE_PATH = Path("bronze") / "cards.parquet"
TEMPORARY_SUFFIX = ".tmp"

_RELEASE_DATE_FORMATS = ("%d %b %y", "%Y-%m-%d")

BRONZE_CARD_PRINT_SCHEMA = pa.DataFrameSchema(
    columns={
        "url": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
            unique=True,
        ),
        "set_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "number": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d+$"),
            nullable=False,
        ),
        "name": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "card_type": pa.Column(
            str,
            checks=pa.Check.isin(["pokemon", "trainer"]),
            nullable=False,
        ),
        "trainer_type": pa.Column(str, nullable=False),
        "element": pa.Column(str, nullable=False),
        "stage": pa.Column(str, nullable=False),
        "evolves_from": pa.Column(str, nullable=False),
        "hp": pa.Column(
            "Int64",
            checks=pa.Check.in_range(10, 500),
            nullable=True,
        ),
        "weakness": pa.Column(str, nullable=False),
        "retreat_cost": pa.Column(
            "int64",
            checks=pa.Check.in_range(0, 10),
            nullable=False,
        ),
        "ability_name": pa.Column(str, nullable=False),
        "ability_text": pa.Column(str, nullable=False),
        "attacks_json": pa.Column(str, nullable=False),
        "effect": pa.Column(str, nullable=False),
        "rarity": pa.Column(str, nullable=False),
        "pack": pa.Column(str, nullable=False),
        "illustrator": pa.Column(str, nullable=False),
        "set_name": pa.Column(str, nullable=False),
        "set_release_date": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}-\d{2}$"),
            nullable=True,
        ),
        "set_card_count": pa.Column(
            "Int64",
            checks=pa.Check.ge(0),
            nullable=True,
        ),
        "image_url": pa.Column(str, nullable=False),
    },
    strict=True,
    unique=["set_id", "number"],
    checks=pa.Check(
        lambda df: len(df) > 0,
        error="bronze card catalog must not be empty",
    ),
)

_BRONZE_COLUMNS = tuple(BRONZE_CARD_PRINT_SCHEMA.columns.keys())


class BronzeCardValidationError(ValueError):
    """Raised when Bronze Card Print records fail Pandera schema validation."""


def normalize_release_date(raw_date: str | None) -> str | None:
    """Normalize a Limitless set release date to ISO YYYY-MM-DD, or None if blank."""
    if raw_date is None:
        return None
    if not isinstance(raw_date, str):
        raise BronzeCardValidationError(
            f"set release_date must be a string or None, got {type(raw_date).__name__}"
        )
    text = raw_date.strip()
    if not text:
        return None
    for fmt in _RELEASE_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise BronzeCardValidationError(f"unrecognized set release_date: {raw_date!r}")


@dataclass(frozen=True, slots=True)
class _SetMetadata:
    name: str
    release_date: str | None
    card_count: int | None


def _validate_int_field(
    value: Any, *, field_name: str, context: str, allow_none: bool
) -> int | None:
    if value is None:
        if allow_none:
            return None
        raise BronzeCardValidationError(f"{field_name} must not be None for {context!r}")
    if isinstance(value, bool) or not isinstance(value, int):
        raise BronzeCardValidationError(
            f"{field_name} must be an int for {context!r}, got {type(value).__name__}"
        )
    return value


def _set_metadata_index(
    sets: Sequence[Mapping[str, Any]],
) -> dict[str, _SetMetadata]:
    index: dict[str, _SetMetadata] = {}
    for item in sets:
        set_id = item.get("set_id")
        if not isinstance(set_id, str) or not set_id:
            continue
        raw_name = item.get("name")
        set_name = raw_name if isinstance(raw_name, str) else ""
        release_date = normalize_release_date(item.get("release_date"))
        card_count = _validate_int_field(
            item.get("card_count"),
            field_name="card_count",
            context=f"set {set_id}",
            allow_none=True,
        )
        index[set_id] = _SetMetadata(
            name=set_name,
            release_date=release_date,
            card_count=card_count,
        )
    return index


def _build_rows(
    cards: Sequence[CardSchema],
    set_index: Mapping[str, _SetMetadata],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for card in cards:
        if not isinstance(card.attacks, list):
            raise BronzeCardValidationError(
                f"attacks must be a list for {card.url!r}"
            )
        hp = _validate_int_field(
            card.hp, field_name="hp", context=card.url, allow_none=True
        )
        retreat_cost = _validate_int_field(
            card.retreat_cost,
            field_name="retreat_cost",
            context=card.url,
            allow_none=False,
        )
        meta = set_index.get(card.set_id)
        set_name = card.set_name or (meta.name if meta else "")
        set_release_date = meta.release_date if meta else None
        set_card_count = meta.card_count if meta else None
        rows.append(
            {
                "url": card.url,
                "set_id": card.set_id,
                "number": card.number,
                "name": card.name,
                "card_type": card.card_type,
                "trainer_type": card.trainer_type,
                "element": card.element,
                "stage": card.stage,
                "evolves_from": card.evolves_from,
                "hp": hp,
                "weakness": card.weakness,
                "retreat_cost": retreat_cost,
                "ability_name": card.ability_name,
                "ability_text": card.ability_text,
                "attacks_json": json.dumps(
                    card.attacks, ensure_ascii=False, sort_keys=True
                ),
                "effect": card.effect,
                "rarity": card.rarity,
                "pack": card.pack,
                "illustrator": card.illustrator,
                "set_name": set_name,
                "set_release_date": set_release_date,
                "set_card_count": set_card_count,
                "image_url": card.image_url,
            }
        )
    return rows


def _validate_bronze_frame(frame: pd.DataFrame) -> pd.DataFrame:
    try:
        return BRONZE_CARD_PRINT_SCHEMA.validate(frame, lazy=True)
    except (SchemaError, SchemaErrors) as exc:
        raise BronzeCardValidationError(
            f"Bronze Card Print schema validation failed: {exc}"
        ) from exc


def build_bronze_cards_frame(
    cards: Sequence[CardSchema],
    sets: Sequence[Mapping[str, Any]] = (),
) -> pd.DataFrame:
    """Construct and Pandera-validate the Bronze Card Print DataFrame."""
    set_index = _set_metadata_index(sets)
    rows = _build_rows(cards, set_index)
    if not rows:
        frame = pd.DataFrame(columns=list(_BRONZE_COLUMNS))
    else:
        frame = pd.DataFrame(rows, columns=list(_BRONZE_COLUMNS))
    frame["hp"] = pd.Series(frame["hp"], dtype="Int64")
    frame["retreat_cost"] = pd.Series(frame["retreat_cost"], dtype="int64")
    frame["set_card_count"] = pd.Series(frame["set_card_count"], dtype="Int64")
    frame["set_release_date"] = pd.Series(frame["set_release_date"], dtype="object")
    return _validate_bronze_frame(frame)


def write_bronze_cards_parquet(
    frame: pd.DataFrame,
    path: Path,
) -> Path:
    """Validate and atomically write a Bronze Card Print Parquet file."""
    validated = _validate_bronze_frame(frame)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f"{path.name}{TEMPORARY_SUFFIX}")
    try:
        validated.to_parquet(staging, index=False, engine="pyarrow")
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return path
