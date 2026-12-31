"""Stateless decklist text parser and URL share parameter codec (ADR-0001)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

_HEADER_LINE_RE = re.compile(
    r"^(?:pok[eé]mon|trainer|trainers|energy|total(?:\s+cards)?|deck)\b(?:\s*[:(\-].*)?$",
    re.IGNORECASE,
)
_SET_CODE_PATTERN = r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)?"
_CARD_NUM_PATTERN = r"[0-9]+[A-Za-z]*"
_PRINT_TOKEN_PATTERN = rf"{_SET_CODE_PATTERN}-{_CARD_NUM_PATTERN}"

# Matches: "2 A1-96", "2x P-A-7", "2 A1 96", "2 P-A 7", "2 A1/96", "2 <16-hex-card-id>"
_COUNT_PREFIX_ID_RE = re.compile(
    rf"^(?P<count>[1-9][0-9]*)\s*[xX×]?\s+"
    rf"(?:(?P<set>{_SET_CODE_PATTERN})[\s\-/](?P<num>{_CARD_NUM_PATTERN})"
    rf"|(?P<card_id>[0-9a-fA-F]{{16}}))$"
)
# Matches: "A1-96:2", "A1-96 x2", "A1-96 2", "<16-hex>:2"
_ID_SUFFIX_COUNT_RE = re.compile(
    rf"^(?P<id>{_PRINT_TOKEN_PATTERN}|[0-9a-fA-F]{{16}})"
    rf"\s*(?:[:xX×]\s*|\s+[xX×]?)(?P<count>[1-9][0-9]*)$"
)
# Matches bare print/card ID: "A1-96", "P-A-7", "<16-hex>"
_BARE_ID_RE = re.compile(rf"^(?P<id>{_PRINT_TOKEN_PATTERN}|[0-9a-fA-F]{{16}})$")
# Matches Limitless export: "2 Pikachu ex A1 96", "2 Professor's Research P-A 7",
# "2x Zapdos ex (A1-104)", "Pikachu ex A1 96".
# Name must start with a non-digit so invalid lines like "0 Pikachu ex A1 96" are rejected.
_NAMED_LIMITLESS_RE = re.compile(
    rf"^(?:(?P<count>[1-9][0-9]*)\s*[xX×]?\s+)?"
    rf"(?P<name>[^\d\s].*?)\s+\(?(?P<set>{_SET_CODE_PATTERN})[\s\-/](?P<num>{_CARD_NUM_PATTERN})\)?$"
)


@dataclass(frozen=True, slots=True)
class DeckCardInput:
    """Single card line in a stateless deck diagnosis request."""

    identifier: str
    count: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.identifier, str) or not self.identifier.strip():
            raise ValueError("identifier must be a non-empty string")
        if type(self.count) is not int or self.count < 1:
            raise ValueError("count must be a positive integer")


@dataclass(frozen=True, slots=True)
class ParsedDecklist:
    """Result of parsing user-pasted decklist text into structured card lines."""

    cards: tuple[DeckCardInput, ...]
    unparsed_lines: tuple[str, ...]


def parse_decklist_text(text: str) -> ParsedDecklist:
    """Parse pasted decklist lines (Limitless export or compact IDs) into DeckCardInput."""
    cards: list[DeckCardInput] = []
    unparsed: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or _HEADER_LINE_RE.match(line):
            continue

        match = _COUNT_PREFIX_ID_RE.match(line)
        if match:
            count = int(match.group("count"))
            card_id = match.group("card_id")
            identifier = card_id if card_id else f"{match.group('set')}-{match.group('num')}"
            cards.append(DeckCardInput(identifier, count))
            continue

        match = _ID_SUFFIX_COUNT_RE.match(line)
        if match:
            cards.append(DeckCardInput(match.group("id"), int(match.group("count"))))
            continue

        match = _BARE_ID_RE.match(line)
        if match:
            cards.append(DeckCardInput(match.group("id"), 1))
            continue

        match = _NAMED_LIMITLESS_RE.match(line)
        if match:
            count_text = match.group("count")
            count = int(count_text) if count_text else 1
            cards.append(DeckCardInput(f"{match.group('set')}-{match.group('num')}", count))
            continue

        unparsed.append(line)

    return ParsedDecklist(cards=tuple(cards), unparsed_lines=tuple(unparsed))


def encode_deck_share_param(cards: Sequence[DeckCardInput]) -> str:
    """Encode a deck into a compact stateless URL query parameter string."""
    merged: dict[str, int] = {}
    for card in cards:
        key = card.identifier.strip()
        merged[key] = merged.get(key, 0) + card.count
    return ",".join(f"{identifier}:{count}" for identifier, count in merged.items())


def decode_deck_share_param(raw: str) -> tuple[DeckCardInput, ...]:
    """Decode a stateless URL query parameter string back into DeckCardInput entries."""
    result: list[DeckCardInput] = []
    for token in raw.split(","):
        piece = token.strip()
        if not piece:
            continue
        if ":" in piece:
            parts = piece.split(":")
            if len(parts) != 2:
                continue
            identifier, count_raw = parts[0].strip(), parts[1].strip()
            if not identifier or not count_raw.isdigit():
                continue
            count = int(count_raw)
            if count < 1:
                continue
            result.append(DeckCardInput(identifier, count))
        else:
            result.append(DeckCardInput(piece, 1))
    return tuple(result)


def format_decklist_text(cards: Sequence[DeckCardInput]) -> str:
    """Format deck entries as concise pasteable lines."""
    return "\n".join(f"{card.count} {card.identifier}" for card in cards)
