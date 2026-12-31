"""Bronze Tournament, Entry, Submitted Decklist, and Match Parquet pipeline."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.pandas as pa
import pyarrow as arrow
import pyarrow.parquet as pq
from pandera.errors import SchemaError, SchemaErrors

from .fetch import FetchError
from .results import CollectionFailure, CollectionResult
from .tournament_dataset import (
    DEFAULT_MAX_PAGES,
    DEFAULT_PAGE_SIZE,
    TournamentSource,
    paginate_tournaments,
    resolve_backfill_after,
)

Logger = Callable[[str], None]
BRONZE_TABLE_NAMES = ("tournaments", "entries", "entry_cards", "matches")
# Write child tables before tournaments so tournaments acts as a crash-safe commit marker.
_BRONZE_WRITE_ORDER = ("entries", "entry_cards", "matches", "tournaments")
PARTITION_FILENAME = "data.parquet"
TEMPORARY_SUFFIX = ".tmp"
_NON_CARD_DECKLIST_KEYS = frozenset({"energy"})


class BronzeTournamentValidationError(ValueError):
    """Raised when Bronze tournament records fail Pandera schema validation."""


def _validate_match_result_invariants(df: pd.DataFrame) -> bool:
    """Enforce consistency between result_status, player2_id, and winner_player_id."""
    if df.empty:
        return True
    is_win = df["result_status"] == "win"
    is_bye = df["result_status"] == "bye"
    is_draw_or_unplayed = df["result_status"].isin(["draw", "unplayed"])

    valid_win = (
        df.loc[is_win, "player2_id"].notna()
        & df.loc[is_win, "winner_player_id"].notna()
        & (
            (df.loc[is_win, "winner_player_id"] == df.loc[is_win, "player1_id"])
            | (df.loc[is_win, "winner_player_id"] == df.loc[is_win, "player2_id"])
        )
    )
    valid_bye = df.loc[is_bye, "player2_id"].isna() & df.loc[is_bye, "winner_player_id"].isna()
    valid_other = (
        df.loc[is_draw_or_unplayed, "player2_id"].notna()
        & df.loc[is_draw_or_unplayed, "winner_player_id"].isna()
    )
    return bool(valid_win.all() and valid_bye.all() and valid_other.all())


BRONZE_TOURNAMENTS_SCHEMA = pa.DataFrameSchema(
    columns={
        "tournament_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
            unique=True,
        ),
        "name": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "game": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "date": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}-\d{2}"),
            nullable=False,
        ),
        "tournament_date": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}-\d{2}$"),
            nullable=False,
        ),
        "format": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "players": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "organizer_id": pa.Column(
            "Int64",
            checks=pa.Check.ge(0),
            nullable=True,
        ),
        "year_month": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}$"),
            nullable=False,
        ),
    },
    strict=True,
)

BRONZE_ENTRIES_SCHEMA = pa.DataFrameSchema(
    columns={
        "tournament_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "player_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "player_name": pa.Column(str, nullable=True),
        "country": pa.Column(str, nullable=True),
        "placing": pa.Column(
            "Int64",
            checks=pa.Check.ge(1),
            nullable=True,
        ),
        "wins": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "losses": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "ties": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "drop_round": pa.Column(
            "Int64",
            checks=pa.Check.ge(0),
            nullable=True,
        ),
        "archetype_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "archetype_name": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "has_decklist": pa.Column("bool", nullable=False),
        "decklist_card_count": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "is_multi_deck": pa.Column("bool", nullable=False),
        "year_month": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}$"),
            nullable=False,
        ),
    },
    strict=True,
    unique=["tournament_id", "player_id"],
)

BRONZE_ENTRY_CARDS_SCHEMA = pa.DataFrameSchema(
    columns={
        "tournament_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "player_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "card_category": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "set_code": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "card_number": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "card_name": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "count": pa.Column(
            "int64",
            checks=pa.Check.ge(1),
            nullable=False,
        ),
        "year_month": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}$"),
            nullable=False,
        ),
    },
    strict=True,
    unique=["tournament_id", "player_id", "card_category", "set_code", "card_number"],
)

BRONZE_MATCHES_SCHEMA = pa.DataFrameSchema(
    columns={
        "tournament_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "match_index": pa.Column(
            "int64",
            checks=pa.Check.ge(0),
            nullable=False,
        ),
        "round": pa.Column(
            "Int64",
            checks=pa.Check.ge(1),
            nullable=True,
        ),
        "phase_code": pa.Column(
            "Int64",
            checks=pa.Check.ge(1),
            nullable=True,
        ),
        "phase": pa.Column(
            str,
            checks=pa.Check.isin(["swiss", "top_cut", "unknown"]),
            nullable=False,
        ),
        "table_number": pa.Column(
            "Int64",
            checks=pa.Check.ge(0),
            nullable=True,
        ),
        "bracket_match": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "player1_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=False,
        ),
        "player2_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "winner_player_id": pa.Column(
            str,
            checks=pa.Check.str_length(min_value=1),
            nullable=True,
        ),
        "result_status": pa.Column(
            str,
            checks=pa.Check.isin(["win", "draw", "bye", "unplayed"]),
            nullable=False,
        ),
        "year_month": pa.Column(
            str,
            checks=pa.Check.str_matches(r"^\d{4}-\d{2}$"),
            nullable=False,
        ),
    },
    strict=True,
    unique=["tournament_id", "match_index"],
    checks=pa.Check(
        _validate_match_result_invariants,
        error="match result_status, player2_id, and winner_player_id invariants violated",
    ),
)

_SCHEMAS: dict[str, pa.DataFrameSchema] = {
    "tournaments": BRONZE_TOURNAMENTS_SCHEMA,
    "entries": BRONZE_ENTRIES_SCHEMA,
    "entry_cards": BRONZE_ENTRY_CARDS_SCHEMA,
    "matches": BRONZE_MATCHES_SCHEMA,
}

_COLUMN_DTYPES: dict[str, dict[str, str]] = {
    "tournaments": {
        "tournament_id": "object",
        "name": "object",
        "game": "object",
        "date": "object",
        "tournament_date": "object",
        "format": "object",
        "players": "int64",
        "organizer_id": "Int64",
        "year_month": "object",
    },
    "entries": {
        "tournament_id": "object",
        "player_id": "object",
        "player_name": "object",
        "country": "object",
        "placing": "Int64",
        "wins": "int64",
        "losses": "int64",
        "ties": "int64",
        "drop_round": "Int64",
        "archetype_id": "object",
        "archetype_name": "object",
        "has_decklist": "bool",
        "decklist_card_count": "int64",
        "is_multi_deck": "bool",
        "year_month": "object",
    },
    "entry_cards": {
        "tournament_id": "object",
        "player_id": "object",
        "card_category": "object",
        "set_code": "object",
        "card_number": "object",
        "card_name": "object",
        "count": "int64",
        "year_month": "object",
    },
    "matches": {
        "tournament_id": "object",
        "match_index": "int64",
        "round": "Int64",
        "phase_code": "Int64",
        "phase": "object",
        "table_number": "Int64",
        "bracket_match": "object",
        "player1_id": "object",
        "player2_id": "object",
        "winner_player_id": "object",
        "result_status": "object",
        "year_month": "object",
    },
}


_ARROW_SCHEMAS: dict[str, arrow.Schema] = {
    "tournaments": arrow.schema(
        [
            arrow.field("tournament_id", arrow.string(), nullable=False),
            arrow.field("name", arrow.string(), nullable=False),
            arrow.field("game", arrow.string(), nullable=False),
            arrow.field("date", arrow.string(), nullable=False),
            arrow.field("tournament_date", arrow.string(), nullable=False),
            arrow.field("format", arrow.string(), nullable=True),
            arrow.field("players", arrow.int64(), nullable=False),
            arrow.field("organizer_id", arrow.int64(), nullable=True),
            arrow.field("year_month", arrow.string(), nullable=False),
        ]
    ),
    "entries": arrow.schema(
        [
            arrow.field("tournament_id", arrow.string(), nullable=False),
            arrow.field("player_id", arrow.string(), nullable=False),
            arrow.field("player_name", arrow.string(), nullable=True),
            arrow.field("country", arrow.string(), nullable=True),
            arrow.field("placing", arrow.int64(), nullable=True),
            arrow.field("wins", arrow.int64(), nullable=False),
            arrow.field("losses", arrow.int64(), nullable=False),
            arrow.field("ties", arrow.int64(), nullable=False),
            arrow.field("drop_round", arrow.int64(), nullable=True),
            arrow.field("archetype_id", arrow.string(), nullable=True),
            arrow.field("archetype_name", arrow.string(), nullable=True),
            arrow.field("has_decklist", arrow.bool_(), nullable=False),
            arrow.field("decklist_card_count", arrow.int64(), nullable=False),
            arrow.field("is_multi_deck", arrow.bool_(), nullable=False),
            arrow.field("year_month", arrow.string(), nullable=False),
        ]
    ),
    "entry_cards": arrow.schema(
        [
            arrow.field("tournament_id", arrow.string(), nullable=False),
            arrow.field("player_id", arrow.string(), nullable=False),
            arrow.field("card_category", arrow.string(), nullable=False),
            arrow.field("set_code", arrow.string(), nullable=False),
            arrow.field("card_number", arrow.string(), nullable=False),
            arrow.field("card_name", arrow.string(), nullable=False),
            arrow.field("count", arrow.int64(), nullable=False),
            arrow.field("year_month", arrow.string(), nullable=False),
        ]
    ),
    "matches": arrow.schema(
        [
            arrow.field("tournament_id", arrow.string(), nullable=False),
            arrow.field("match_index", arrow.int64(), nullable=False),
            arrow.field("round", arrow.int64(), nullable=True),
            arrow.field("phase_code", arrow.int64(), nullable=True),
            arrow.field("phase", arrow.string(), nullable=False),
            arrow.field("table_number", arrow.int64(), nullable=True),
            arrow.field("bracket_match", arrow.string(), nullable=True),
            arrow.field("player1_id", arrow.string(), nullable=False),
            arrow.field("player2_id", arrow.string(), nullable=True),
            arrow.field("winner_player_id", arrow.string(), nullable=True),
            arrow.field("result_status", arrow.string(), nullable=False),
            arrow.field("year_month", arrow.string(), nullable=False),
        ]
    ),
}


@dataclass(frozen=True, slots=True)
class TournamentBronzeOptions:
    """Configuration for paginated Bronze tournament backfill and incremental runs."""

    after: str | None = None
    before: str | None = None
    lookback_days: int | None = None
    reference_date: date | None = None
    min_players: int = 0
    max_tournaments: int | None = None
    page_size: int = DEFAULT_PAGE_SIZE
    max_pages: int = DEFAULT_MAX_PAGES


@dataclass(frozen=True, slots=True)
class TournamentBronzeSummary:
    """Outcome summary of one Bronze tournament ingestion run."""

    selected_tournaments: int
    ingested_tournament_ids: list[str]
    skipped_existing_tournament_ids: list[str]
    failed_tournament_ids: list[str]
    written_partitions: list[str]
    row_counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class BronzeTournamentFrames:
    """Validated Bronze DataFrames for tournaments, entries, submitted decklists, and matches."""

    tournaments: pd.DataFrame
    entries: pd.DataFrame
    entry_cards: pd.DataFrame
    matches: pd.DataFrame

    def by_name(self) -> dict[str, pd.DataFrame]:
        return {
            "tournaments": self.tournaments,
            "entries": self.entries,
            "entry_cards": self.entry_cards,
            "matches": self.matches,
        }


def _require_non_empty_str(value: Any, *, field_name: str, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BronzeTournamentValidationError(
            f"{field_name} must be a non-empty string for {context}, got {value!r}"
        )
    return value


def _optional_str(value: Any, *, field_name: str, context: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BronzeTournamentValidationError(
            f"{field_name} must be a string or None for {context}, got {type(value).__name__}"
        )
    return value if value else None


def _require_int(value: Any, *, field_name: str, context: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BronzeTournamentValidationError(
            f"{field_name} must be an int for {context}, got {value!r}"
        )
    return value


def _optional_int(value: Any, *, field_name: str, context: str) -> int | None:
    if value is None:
        return None
    return _require_int(value, field_name=field_name, context=context)


def _parse_iso_date(raw_date: Any, *, context: str) -> tuple[str, str, str]:
    date_text = _require_non_empty_str(raw_date, field_name="date", context=context)
    date_prefix = date_text[:10]
    try:
        datetime.strptime(date_prefix, "%Y-%m-%d")
    except ValueError as exc:
        raise BronzeTournamentValidationError(
            f"invalid ISO date for {context}: {raw_date!r}"
        ) from exc
    return date_text, date_prefix, date_prefix[:7]


def _extract_tournament_row(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise BronzeTournamentValidationError(
            f"tournament row must be a mapping, got {type(raw).__name__}"
        )
    tid = _require_non_empty_str(raw.get("id"), field_name="id", context="tournament")
    ctx = f"tournament {tid!r}"
    name = _require_non_empty_str(raw.get("name"), field_name="name", context=ctx)
    game = _require_non_empty_str(raw.get("game", "POCKET"), field_name="game", context=ctx)
    date_text, tournament_date, year_month = _parse_iso_date(raw.get("date"), context=ctx)
    fmt = _optional_str(raw.get("format"), field_name="format", context=ctx)
    players = _require_int(raw.get("players"), field_name="players", context=ctx)
    organizer_id = _optional_int(
        raw.get("organizerId"), field_name="organizerId", context=ctx
    )
    return {
        "tournament_id": tid,
        "name": name,
        "game": game,
        "date": date_text,
        "tournament_date": tournament_date,
        "format": fmt,
        "players": players,
        "organizer_id": organizer_id,
        "year_month": year_month,
    }


def _extract_entries_and_cards(
    tournament_id: str,
    year_month: str,
    standings: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entry_rows: list[dict[str, Any]] = []
    card_rows: list[dict[str, Any]] = []

    for index, row in enumerate(standings):
        if not isinstance(row, Mapping):
            raise BronzeTournamentValidationError(
                f"tournament {tournament_id!r} entry[{index}] must be a mapping, "
                f"got {type(row).__name__}"
            )
        player_id = _require_non_empty_str(
            row.get("player"),
            field_name="player",
            context=f"tournament {tournament_id!r} entry[{index}]",
        )
        ctx = f"tournament {tournament_id!r} player {player_id!r}"

        record = row.get("record")
        if record is None:
            record = {}
        if not isinstance(record, Mapping):
            raise BronzeTournamentValidationError(
                f"record must be a mapping for {ctx}, got {type(record).__name__}"
            )
        wins = _require_int(record.get("wins", 0), field_name="record.wins", context=ctx)
        losses = _require_int(record.get("losses", 0), field_name="record.losses", context=ctx)
        ties = _require_int(record.get("ties", 0), field_name="record.ties", context=ctx)

        deck = row.get("deck")
        if deck is not None and not isinstance(deck, Mapping):
            raise BronzeTournamentValidationError(
                f"deck must be a mapping or None for {ctx}, got {type(deck).__name__}"
            )
        archetype_id = (
            _optional_str(deck.get("id"), field_name="deck.id", context=ctx)
            if deck is not None
            else None
        )
        archetype_name = (
            _optional_str(deck.get("name"), field_name="deck.name", context=ctx)
            if deck is not None
            else None
        )

        is_multi_deck = bool(row.get("decks") or row.get("decklists"))
        decklist = row.get("decklist")
        if decklist is not None and not isinstance(decklist, Mapping):
            raise BronzeTournamentValidationError(
                f"decklist must be a mapping or None for {ctx}, got {type(decklist).__name__}"
            )

        aggregated_cards: dict[tuple[str, str, str], dict[str, Any]] = {}
        if decklist:
            for category, items in decklist.items():
                if category in _NON_CARD_DECKLIST_KEYS or items is None:
                    continue
                if not isinstance(items, list):
                    raise BronzeTournamentValidationError(
                        f"decklist[{category!r}] must be a list for {ctx}"
                    )
                for item in items:
                    if not isinstance(item, Mapping):
                        raise BronzeTournamentValidationError(
                            f"decklist[{category!r}] item must be a mapping for {ctx}"
                        )
                    set_code = _require_non_empty_str(
                        item.get("set"), field_name="set", context=ctx
                    )
                    raw_number = item.get("number")
                    if isinstance(raw_number, int) and not isinstance(raw_number, bool):
                        card_number = str(raw_number)
                    else:
                        card_number = _require_non_empty_str(
                            raw_number, field_name="number", context=ctx
                        )
                    card_name = _require_non_empty_str(
                        item.get("name"), field_name="name", context=ctx
                    )
                    count = _require_int(
                        item.get("count"), field_name="count", context=ctx
                    )
                    if count < 1:
                        raise BronzeTournamentValidationError(
                            f"card count must be >= 1 for {ctx} ({set_code}/{card_number}), "
                            f"got {count}"
                        )
                    key = (str(category), set_code, card_number)
                    existing = aggregated_cards.get(key)
                    if existing is None:
                        aggregated_cards[key] = {
                            "tournament_id": tournament_id,
                            "player_id": player_id,
                            "card_category": str(category),
                            "set_code": set_code,
                            "card_number": card_number,
                            "card_name": card_name,
                            "count": count,
                            "year_month": year_month,
                        }
                    else:
                        existing["count"] += count

        player_cards = list(aggregated_cards.values())
        card_rows.extend(player_cards)
        total_cards = sum(int(card["count"]) for card in player_cards)

        entry_rows.append(
            {
                "tournament_id": tournament_id,
                "player_id": player_id,
                "player_name": _optional_str(
                    row.get("name"), field_name="name", context=ctx
                ),
                "country": _optional_str(
                    row.get("country"), field_name="country", context=ctx
                ),
                "placing": _optional_int(
                    row.get("placing"), field_name="placing", context=ctx
                ),
                "wins": wins,
                "losses": losses,
                "ties": ties,
                "drop_round": _optional_int(
                    row.get("drop"), field_name="drop", context=ctx
                ),
                "archetype_id": archetype_id,
                "archetype_name": archetype_name,
                "has_decklist": total_cards > 0,
                "decklist_card_count": total_cards,
                "is_multi_deck": is_multi_deck,
                "year_month": year_month,
            }
        )

    return entry_rows, card_rows


def _resolve_phase(phase_code: int | None, bracket_match: str | None) -> str:
    # Bracket match labels (e.g. T16-1, T8-2) explicitly identify elimination rounds,
    # even in single-elimination tournaments where phase_code == 1.
    if bracket_match is not None:
        return "top_cut"
    if phase_code == 1:
        return "swiss"
    if phase_code is not None and phase_code >= 2:
        return "top_cut"
    return "unknown"


def _extract_matches(
    tournament_id: str,
    year_month: str,
    pairings: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    match_rows: list[dict[str, Any]] = []
    for index, pairing in enumerate(pairings):
        ctx = f"tournament {tournament_id!r} match[{index}]"
        if not isinstance(pairing, Mapping):
            raise BronzeTournamentValidationError(
                f"{ctx} must be a mapping, got {type(pairing).__name__}"
            )
        player1_id = _require_non_empty_str(
            pairing.get("player1"), field_name="player1", context=ctx
        )
        player2_id = _optional_str(
            pairing.get("player2"), field_name="player2", context=ctx
        )
        phase_code = _optional_int(
            pairing.get("phase"), field_name="phase", context=ctx
        )
        bracket_match = _optional_str(
            pairing.get("match"), field_name="match", context=ctx
        )
        raw_winner = pairing.get("winner")

        result_status: str
        winner_player_id: str | None
        if player2_id is None:
            valid_bye_winner = (
                raw_winner is None
                or (not isinstance(raw_winner, bool) and raw_winner == -1)
                or raw_winner == player1_id
            )
            if not valid_bye_winner:
                raise BronzeTournamentValidationError(
                    f"unexpected winner value on bye for {ctx}: {raw_winner!r}"
                )
            result_status = "bye"
            winner_player_id = None
        elif not isinstance(raw_winner, bool) and raw_winner == 0:
            result_status = "draw"
            winner_player_id = None
        elif raw_winner is None or (not isinstance(raw_winner, bool) and raw_winner == -1):
            result_status = "unplayed"
            winner_player_id = None
        elif isinstance(raw_winner, str) and raw_winner:
            result_status = "win"
            winner_player_id = raw_winner
        else:
            raise BronzeTournamentValidationError(
                f"unexpected winner value for {ctx}: {raw_winner!r}"
            )

        match_rows.append(
            {
                "tournament_id": tournament_id,
                "match_index": index,
                "round": _optional_int(
                    pairing.get("round"), field_name="round", context=ctx
                ),
                "phase_code": phase_code,
                "phase": _resolve_phase(phase_code, bracket_match),
                "table_number": _optional_int(
                    pairing.get("table"), field_name="table", context=ctx
                ),
                "bracket_match": bracket_match,
                "player1_id": player1_id,
                "player2_id": player2_id,
                "winner_player_id": winner_player_id,
                "result_status": result_status,
                "year_month": year_month,
            }
        )
    return match_rows


def _coerce_frame_dtypes(table_name: str, frame: pd.DataFrame) -> pd.DataFrame:
    dtypes = _COLUMN_DTYPES[table_name]
    columns = list(dtypes.keys())
    if frame.empty:
        return pd.DataFrame(
            {col: pd.Series(dtype=dtype) for col, dtype in dtypes.items()},
            columns=columns,
        )
    coerced = frame.loc[:, columns].copy()
    for col, dtype in dtypes.items():
        if dtype == "object":
            coerced[col] = coerced[col].where(coerced[col].notna(), None).astype("object")
        else:
            coerced[col] = pd.Series(coerced[col], dtype=dtype)
    return coerced


def _build_typed_frame(table_name: str, rows: list[dict[str, Any]]) -> pd.DataFrame:
    columns = list(_COLUMN_DTYPES[table_name].keys())
    raw_frame = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    return validate_bronze_table(table_name, _coerce_frame_dtypes(table_name, raw_frame))


def validate_bronze_table(table_name: str, frame: pd.DataFrame) -> pd.DataFrame:
    """Validate a Bronze tournament DataFrame with its Pandera schema."""
    schema = _SCHEMAS[table_name]
    try:
        return schema.validate(frame, lazy=True)
    except (SchemaError, SchemaErrors) as exc:
        raise BronzeTournamentValidationError(
            f"Bronze {table_name} schema validation failed: {exc}"
        ) from exc


def build_bronze_tournament_frames(
    *,
    tournaments: Sequence[Mapping[str, Any]],
    standings_by_tournament: Mapping[str, Sequence[Mapping[str, Any]]],
    pairings_by_tournament: Mapping[str, Sequence[Mapping[str, Any]]],
) -> BronzeTournamentFrames:
    """Normalize and Pandera-validate raw Limitless payloads into four Bronze DataFrames."""
    tournament_rows: list[dict[str, Any]] = []
    entry_rows: list[dict[str, Any]] = []
    entry_card_rows: list[dict[str, Any]] = []
    match_rows: list[dict[str, Any]] = []

    for raw_tournament in tournaments:
        t_row = _extract_tournament_row(raw_tournament)
        tid = str(t_row["tournament_id"])
        year_month = str(t_row["year_month"])
        tournament_rows.append(t_row)

        t_entries, t_cards = _extract_entries_and_cards(
            tid, year_month, standings_by_tournament.get(tid, ())
        )
        entry_rows.extend(t_entries)
        entry_card_rows.extend(t_cards)
        match_rows.extend(
            _extract_matches(tid, year_month, pairings_by_tournament.get(tid, ()))
        )

    return BronzeTournamentFrames(
        tournaments=_build_typed_frame("tournaments", tournament_rows),
        entries=_build_typed_frame("entries", entry_rows),
        entry_cards=_build_typed_frame("entry_cards", entry_card_rows),
        matches=_build_typed_frame("matches", match_rows),
    )


def _partition_path(output_directory: Path, table_name: str, year_month: str) -> Path:
    return output_directory / table_name / f"year_month={year_month}" / PARTITION_FILENAME


def _load_existing_tournament_ids(output_directory: Path) -> set[str]:
    tournaments_root = output_directory / "tournaments"
    if not tournaments_root.exists():
        return set()
    existing_ids: set[str] = set()
    for parquet_file in sorted(tournaments_root.glob(f"year_month=*/{PARTITION_FILENAME}")):
        table = pq.read_table(parquet_file, columns=["tournament_id"])
        existing_ids.update(
            tid for tid in table.column("tournament_id").to_pylist() if isinstance(tid, str)
        )
    return existing_ids


def _read_partition_frame(path: Path, table_name: str) -> pd.DataFrame:
    frame = pq.read_table(path).to_pandas()
    return _coerce_frame_dtypes(table_name, frame)


def _write_partition_parquet_atomic(
    table_name: str,
    frame: pd.DataFrame,
    path: Path,
    *,
    already_validated: bool = False,
) -> Path:
    validated = (
        frame
        if already_validated
        else validate_bronze_table(table_name, _coerce_frame_dtypes(table_name, frame))
    )
    arrow_table = arrow.Table.from_pandas(
        validated, schema=_ARROW_SCHEMAS[table_name], preserve_index=False
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f"{path.name}{TEMPORARY_SUFFIX}")
    try:
        pq.write_table(arrow_table, staging)
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise
    return path


def collect_tournament_bronze(
    options: TournamentBronzeOptions,
    source: TournamentSource,
    output_directory: Path,
    *,
    log: Logger = print,
) -> CollectionResult[TournamentBronzeSummary]:
    """Incrementally collect tournaments into Hive-partitioned Bronze Parquet tables.

    Already-ingested ``tournament_id`` values are skipped idempotently without
    re-fetching upstream endpoints or touching historical partitions. Every table
    and touched partition is Pandera-validated before any file is written.

    Note: Multi-deck conquest tournaments (which report plural ``decks``/``decklists``
    per player rather than a single 20-card Submitted Decklist) preserve their
    ``Tournament Entry`` row with ``is_multi_deck=True`` and leave ``entry_cards``
    at the single-deck 20-card grain.
    """
    after = resolve_backfill_after(
        after=options.after,
        before=options.before,
        lookback_days=options.lookback_days,
        reference_date=options.reference_date,
    )
    selected = paginate_tournaments(
        source,
        after=after,
        before=options.before,
        min_players=options.min_players,
        max_tournaments=options.max_tournaments,
        page_size=options.page_size,
        max_pages=options.max_pages,
    )

    existing_ids = _load_existing_tournament_ids(output_directory)
    skipped_existing_ids: list[str] = []
    pending_tournaments: list[dict[str, Any]] = []
    for tournament in selected:
        tid = tournament.get("id")
        if isinstance(tid, str) and tid in existing_ids:
            skipped_existing_ids.append(tid)
            continue
        pending_tournaments.append(tournament)

    failures: list[CollectionFailure] = []
    fetched_tournaments: list[dict[str, Any]] = []
    standings_by_tournament: dict[str, list[dict[str, Any]]] = {}
    pairings_by_tournament: dict[str, list[dict[str, Any]]] = {}

    for tournament in pending_tournaments:
        tid = str(tournament.get("id", ""))
        try:
            standings = source.get_standings(tid)
            pairings = source.get_pairings(tid)
        except FetchError as exc:
            failures.append(CollectionFailure(tid, str(exc)))
            log(f"  ! failed {tid} ({tournament.get('name', '')}): {exc}")
            continue
        fetched_tournaments.append(tournament)
        standings_by_tournament[tid] = standings
        pairings_by_tournament[tid] = pairings

    if not fetched_tournaments:
        row_counts = {name: 0 for name in BRONZE_TABLE_NAMES}
        log(
            f"done: 0 new tournament(s), {len(skipped_existing_ids)} skipped, "
            f"{len(failures)} failed -> {output_directory}"
        )
        return CollectionResult(
            collected_count=0,
            skipped_count=len(skipped_existing_ids),
            failures=failures,
            artifacts={name: output_directory / name for name in BRONZE_TABLE_NAMES},
            summary=TournamentBronzeSummary(
                selected_tournaments=len(selected),
                ingested_tournament_ids=[],
                skipped_existing_tournament_ids=skipped_existing_ids,
                failed_tournament_ids=[failure.item_id for failure in failures],
                written_partitions=[],
                row_counts=row_counts,
            ),
        )

    new_frames = build_bronze_tournament_frames(
        tournaments=fetched_tournaments,
        standings_by_tournament=standings_by_tournament,
        pairings_by_tournament=pairings_by_tournament,
    )
    new_by_name = new_frames.by_name()
    touched_months = sorted(new_frames.tournaments["year_month"].unique().tolist())

    ingested_ids = [str(item["id"]) for item in fetched_tournaments]
    ingested_id_set = set(ingested_ids)

    # Validate every touched partition across all four tables before writing any file.
    # Stage child tables before tournaments so tournaments acts as a crash-safe commit marker.
    staged_writes: list[tuple[str, Path, pd.DataFrame]] = []
    for year_month in touched_months:
        for table_name in _BRONZE_WRITE_ORDER:
            table_df = new_by_name[table_name]
            month_new = _coerce_frame_dtypes(
                table_name, table_df[table_df["year_month"] == year_month]
            )
            target_path = _partition_path(output_directory, table_name, year_month)
            if target_path.exists():
                existing_df = _read_partition_frame(target_path, table_name)
                # Drop any orphaned rows from an interrupted earlier run for these IDs.
                existing_df = existing_df[~existing_df["tournament_id"].isin(ingested_id_set)]
                combined = _coerce_frame_dtypes(
                    table_name,
                    pd.concat([existing_df, month_new], ignore_index=True),
                )
            else:
                combined = month_new
            validated = validate_bronze_table(table_name, combined)
            staged_writes.append((table_name, target_path, validated))

    for table_name, target_path, validated in staged_writes:
        _write_partition_parquet_atomic(
            table_name, validated, target_path, already_validated=True
        )

    row_counts = {name: len(df) for name, df in new_by_name.items()}
    log(
        f"done: {len(ingested_ids)} new tournament(s), {len(skipped_existing_ids)} skipped, "
        f"{len(failures)} failed across {len(touched_months)} partition(s) -> {output_directory}"
    )
    return CollectionResult(
        collected_count=len(ingested_ids),
        skipped_count=len(skipped_existing_ids),
        failures=failures,
        artifacts={name: output_directory / name for name in BRONZE_TABLE_NAMES},
        summary=TournamentBronzeSummary(
            selected_tournaments=len(selected),
            ingested_tournament_ids=ingested_ids,
            skipped_existing_tournament_ids=skipped_existing_ids,
            failed_tournament_ids=[failure.item_id for failure in failures],
            written_partitions=touched_months,
            row_counts=row_counts,
        ),
    )


def run_bronze_cli(
    options: TournamentBronzeOptions,
    output_dir: Path,
) -> None:
    """Execute Bronze tournament collection from CLI with clean validation exit codes."""
    from .tournament_dataset import HttpTournamentSource

    try:
        with HttpTournamentSource() as source:
            collect_tournament_bronze(options, source, output_dir)
    except BronzeTournamentValidationError as exc:
        print(f"Bronze 驗證失敗，已中止寫入：{exc}")
        raise SystemExit(1) from None


def main() -> None:
    """CLI: python -m scraper.bronze_tournaments — 增量擷取並回補 Bronze 賽事 Parquet。"""
    import argparse

    from project_config import DATA_DIR

    from .tournament_dataset import DEFAULT_BACKFILL_DAYS

    parser = argparse.ArgumentParser(
        description="回補並增量寫入 Limitless POCKET 賽事分區 Bronze Parquet。"
    )
    parser.add_argument("--after", default=None, help="起始日期 YYYY-MM-DD（含）")
    parser.add_argument("--before", default=None, help="結束日期 YYYY-MM-DD（含）")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=DEFAULT_BACKFILL_DAYS,
        help=f"未指定 --after 時往前回補天數（預設 {DEFAULT_BACKFILL_DAYS} 天）",
    )
    parser.add_argument("--min-players", type=int, default=0)
    parser.add_argument("--max", type=int, default=None, dest="max_tournaments")
    parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    parser.add_argument("--output", default=None, help="輸出根目錄（預設 data/bronze）")
    args = parser.parse_args()

    options = TournamentBronzeOptions(
        after=args.after,
        before=args.before,
        lookback_days=None if args.after is not None else args.lookback_days,
        min_players=args.min_players,
        max_tournaments=args.max_tournaments,
        page_size=args.page_size,
    )
    output_dir = Path(args.output) if args.output else DATA_DIR / "bronze"
    run_bronze_cli(options, output_dir)


if __name__ == "__main__":
    main()
