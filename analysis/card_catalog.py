"""Gold DuckDB card catalog query adapter (Card & Card Print)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

MAX_PAGE_SIZE = 200
_REQUIRED_TABLES = frozenset({"dim_card", "dim_card_print"})


@dataclass(frozen=True, slots=True)
class CardAttack:
    name: str
    cost: tuple[str, ...]
    damage: str
    effect: str


@dataclass(frozen=True, slots=True)
class CardPrintRecord:
    print_id: str
    card_id: str
    card_name: str
    url: str
    set_id: str
    set_name: str
    set_release_date: date | None
    format_era_id: str | None
    number: str
    rarity: str
    pack: str
    illustrator: str
    image_url: str
    is_canonical_print: bool


@dataclass(frozen=True, slots=True)
class CardRecord:
    card_id: str
    card_name: str
    card_type: str
    trainer_type: str
    element: str
    stage: str
    evolves_from: str
    hp: int | None
    weakness: str
    retreat_cost: int
    ability_name: str
    ability_text: str
    attacks: tuple[CardAttack, ...]
    effect: str
    is_basic_pokemon: bool
    is_ex: bool
    print_count: int
    canonical_print_id: str
    canonical_set_id: str
    canonical_number: str
    canonical_image_url: str
    first_release_date: date | None


@dataclass(frozen=True, slots=True)
class CardSearchQuery:
    query: str = ""
    set_id: str | None = None
    card_type: str | None = None
    element: str | None = None
    rarity: str | None = None
    pack: str | None = None
    page: int = 1
    page_size: int = 24

    def __post_init__(self) -> None:
        if type(self.page) is not int or self.page < 1:
            raise ValueError("page must be a positive integer")
        if type(self.page_size) is not int or not 1 <= self.page_size <= MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")


@dataclass(frozen=True, slots=True)
class CardSearchPage:
    items: tuple[CardRecord, ...]
    total_count: int
    page: int
    page_size: int
    total_pages: int


@dataclass(frozen=True, slots=True)
class CardDetail:
    card: CardRecord
    prints: tuple[CardPrintRecord, ...]


@dataclass(frozen=True, slots=True)
class SetOption:
    set_id: str
    set_name: str
    release_date: date | None


@dataclass(frozen=True, slots=True)
class CardFilterOptions:
    sets: tuple[SetOption, ...]
    card_types: tuple[str, ...]
    elements: tuple[str, ...]
    rarities: tuple[str, ...]
    packs: tuple[str, ...]


_CARD_SELECT_COLUMNS = """
    c.card_id,
    c.card_name,
    c.card_type,
    c.trainer_type,
    c.element,
    c.stage,
    c.evolves_from,
    c.hp,
    c.weakness,
    c.retreat_cost,
    c.ability_name,
    c.ability_text,
    c.attacks_json,
    c.effect,
    c.is_basic_pokemon,
    c.is_ex,
    c.print_count,
    c.canonical_print_id,
    c.canonical_set_id,
    c.canonical_number,
    c.canonical_image_url,
    c.first_release_date
"""


def _parse_attacks(raw_json: str) -> tuple[CardAttack, ...]:
    if not raw_json:
        return ()
    parsed = json.loads(raw_json)
    if not isinstance(parsed, list):
        return ()
    attacks: list[CardAttack] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        raw_cost = item.get("cost")
        cost = tuple(str(c) for c in raw_cost) if isinstance(raw_cost, list) else ()
        attacks.append(
            CardAttack(
                name=str(item.get("name") or ""),
                cost=cost,
                damage=str(item.get("damage") or ""),
                effect=str(item.get("effect") or ""),
            )
        )
    return tuple(attacks)


def _row_to_card(row: tuple[Any, ...]) -> CardRecord:
    return CardRecord(
        card_id=str(row[0]),
        card_name=str(row[1]),
        card_type=str(row[2]),
        trainer_type=str(row[3]),
        element=str(row[4]),
        stage=str(row[5]),
        evolves_from=str(row[6]),
        hp=int(row[7]) if row[7] is not None else None,
        weakness=str(row[8]),
        retreat_cost=int(row[9]),
        ability_name=str(row[10]),
        ability_text=str(row[11]),
        attacks=_parse_attacks(str(row[12] or "")),
        effect=str(row[13]),
        is_basic_pokemon=bool(row[14]),
        is_ex=bool(row[15]),
        print_count=int(row[16]),
        canonical_print_id=str(row[17]),
        canonical_set_id=str(row[18]),
        canonical_number=str(row[19]),
        canonical_image_url=str(row[20]),
        first_release_date=row[21],
    )


def _row_to_print(row: tuple[Any, ...]) -> CardPrintRecord:
    return CardPrintRecord(
        print_id=str(row[0]),
        card_id=str(row[1]),
        card_name=str(row[2]),
        url=str(row[3]),
        set_id=str(row[4]),
        set_name=str(row[5]),
        set_release_date=row[6],
        format_era_id=str(row[7]) if row[7] is not None else None,
        number=str(row[8]),
        rarity=str(row[9]),
        pack=str(row[10]),
        illustrator=str(row[11]),
        image_url=str(row[12]),
        is_canonical_print=bool(row[13]),
    )


def _clean_filter(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _build_where_clause(query: CardSearchQuery) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    text = query.query.strip().lower()
    if text:
        clauses.append(
            "("
            "contains(lower(c.card_name), ?) "
            "OR contains(lower(c.ability_name), ?) "
            "OR contains(lower(c.ability_text), ?) "
            "OR contains(lower(c.effect), ?) "
            "OR contains(lower(c.attacks_text), ?)"
            ")"
        )
        params.extend([text, text, text, text, text])

    card_type = _clean_filter(query.card_type)
    if card_type is not None:
        clauses.append("c.card_type = ?")
        params.append(card_type.lower())

    element = _clean_filter(query.element)
    if element is not None:
        clauses.append("c.element = ?")
        params.append(element)

    print_clauses: list[str] = []
    set_id = _clean_filter(query.set_id)
    if set_id is not None:
        print_clauses.append("p.set_id = ?")
        params.append(set_id)

    rarity = _clean_filter(query.rarity)
    if rarity is not None:
        print_clauses.append("p.rarity = ?")
        params.append(rarity)

    pack = _clean_filter(query.pack)
    if pack is not None:
        print_clauses.append("p.pack = ?")
        params.append(pack)

    if print_clauses:
        joined = " AND ".join(print_clauses)
        clauses.append(
            f"EXISTS (SELECT 1 FROM dim_card_print p WHERE p.card_id = c.card_id AND {joined})"
        )

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def validate_gold_card_tables(duckdb_path: Path) -> None:
    """Verify the DuckDB file exists and exposes required Gold card tables."""
    if not duckdb_path.is_file():
        raise FileNotFoundError(f"Gold DuckDB file not found: {duckdb_path}")
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        rows = con.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'main'
            """
        ).fetchall()
    existing = {str(row[0]) for row in rows}
    missing = sorted(_REQUIRED_TABLES - existing)
    if missing:
        raise ValueError(f"Gold DuckDB missing required card tables: {', '.join(missing)}")


def search_cards_duckdb(duckdb_path: Path, query: CardSearchQuery) -> CardSearchPage:
    """Execute paginated multi-facet Card search directly against Gold DuckDB."""
    where_sql, params = _build_where_clause(query)
    offset = (query.page - 1) * query.page_size

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        count_row = con.execute(
            f"SELECT COUNT(*) FROM dim_card c {where_sql}",
            params,
        ).fetchone()
        total_count = int(count_row[0]) if count_row is not None else 0

        rows = con.execute(
            f"""
            SELECT {_CARD_SELECT_COLUMNS}
            FROM dim_card c
            {where_sql}
            ORDER BY
                c.first_release_date ASC NULLS LAST,
                c.canonical_set_id ASC,
                c.canonical_number_int ASC NULLS LAST,
                c.canonical_number ASC,
                c.card_id ASC
            LIMIT ? OFFSET ?
            """,
            [*params, query.page_size, offset],
        ).fetchall()

    total_pages = math.ceil(total_count / query.page_size) if total_count > 0 else 0
    return CardSearchPage(
        items=tuple(_row_to_card(row) for row in rows),
        total_count=total_count,
        page=query.page,
        page_size=query.page_size,
        total_pages=total_pages,
    )


def get_card_detail_duckdb(duckdb_path: Path, card_id: str) -> CardDetail | None:
    """Fetch a single Card and all of its associated Card Prints."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        card_row = con.execute(
            f"""
            SELECT {_CARD_SELECT_COLUMNS}
            FROM dim_card c
            WHERE c.card_id = ?
            """,
            [card_id],
        ).fetchone()
        if card_row is None:
            return None

        print_rows = con.execute(
            """
            SELECT
                print_id,
                card_id,
                card_name,
                url,
                set_id,
                set_name,
                set_release_date,
                format_era_id,
                number,
                rarity,
                pack,
                illustrator,
                image_url,
                is_canonical_print
            FROM dim_card_print
            WHERE card_id = ?
            ORDER BY
                is_canonical_print DESC,
                set_release_date ASC NULLS LAST,
                set_id ASC,
                card_number_int ASC NULLS LAST,
                number ASC
            """,
            [card_id],
        ).fetchall()

    return CardDetail(
        card=_row_to_card(card_row),
        prints=tuple(_row_to_print(row) for row in print_rows),
    )


def card_filter_options_duckdb(duckdb_path: Path) -> CardFilterOptions:
    """Fetch distinct filter facets directly from Gold DuckDB."""
    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        set_rows = con.execute(
            """
            SELECT set_id, MAX(set_name) AS set_name, MIN(set_release_date) AS release_date
            FROM dim_card_print
            GROUP BY set_id
            ORDER BY release_date ASC NULLS LAST, set_id ASC
            """
        ).fetchall()
        card_type_rows = con.execute(
            """
            SELECT DISTINCT card_type
            FROM dim_card
            WHERE card_type != ''
            ORDER BY card_type ASC
            """
        ).fetchall()
        element_rows = con.execute(
            """
            SELECT DISTINCT element
            FROM dim_card
            WHERE element != ''
            ORDER BY element ASC
            """
        ).fetchall()
        rarity_rows = con.execute(
            """
            SELECT DISTINCT rarity
            FROM dim_card_print
            WHERE rarity != ''
            ORDER BY rarity ASC
            """
        ).fetchall()
        pack_rows = con.execute(
            """
            SELECT DISTINCT pack
            FROM dim_card_print
            WHERE pack != ''
            ORDER BY pack ASC
            """
        ).fetchall()

    return CardFilterOptions(
        sets=tuple(
            SetOption(set_id=str(row[0]), set_name=str(row[1]), release_date=row[2])
            for row in set_rows
        ),
        card_types=tuple(str(row[0]) for row in card_type_rows),
        elements=tuple(str(row[0]) for row in element_rows),
        rarities=tuple(str(row[0]) for row in rarity_rows),
        packs=tuple(str(row[0]) for row in pack_rows),
    )
