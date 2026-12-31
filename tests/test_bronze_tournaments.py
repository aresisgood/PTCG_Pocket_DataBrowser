"""Tests for paginated tournament backfill and partitioned Bronze Parquet ingestion."""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow.dataset as ds
import pytest

from scraper import bronze_tournaments as bronze_cli
from scraper import tournaments as tournament_cli
from scraper.bronze_tournaments import (
    BronzeTournamentValidationError,
    TournamentBronzeOptions,
    build_bronze_tournament_frames,
    collect_tournament_bronze,
)
from scraper.fetch import FetchError
from scraper.tournament_dataset import (
    HttpTournamentSource,
    InMemoryTournamentSource,
    paginate_tournaments,
    resolve_backfill_after,
)

FIXTURES_API = Path(__file__).parent / "fixtures" / "api"


def _tournament(
    tid: str,
    date_str: str,
    *,
    players: int = 64,
    fmt: str | None = None,
) -> dict[str, Any]:
    return {
        "id": tid,
        "game": "POCKET",
        "name": f"Tournament {tid}",
        "date": date_str,
        "format": fmt,
        "players": players,
        "organizerId": 100,
    }


def test_paginate_tournaments_fetches_multiple_pages_and_stops_at_after_boundary():
    pages_requested: list[tuple[int, int]] = []

    class TrackingSource(InMemoryTournamentSource):
        def list_tournaments(self, limit: int, page: int = 1) -> list[dict[str, Any]]:
            pages_requested.append((limit, page))
            return super().list_tournaments(limit, page=page)

    source = TrackingSource(
        tournaments=[
            _tournament("t5", "2026-12-20T12:00:00.000Z"),
            _tournament("t4", "2026-12-01T12:00:00.000Z"),
            _tournament("t3", "2026-11-15T12:00:00.000Z"),
            _tournament("t2", "2026-10-05T12:00:00.000Z"),
            _tournament("t1", "2026-09-20T12:00:00.000Z"),  # older than after
            _tournament("t0", "2026-08-10T12:00:00.000Z"),  # never fetched
        ],
        standings={},
        pairings={},
    )

    selected = paginate_tournaments(
        source,
        after="2026-10-01",
        before="2026-12-15",
        page_size=2,
    )

    assert [t["id"] for t in selected] == ["t4", "t3", "t2"]
    # Page 1: [t5, t4], Page 2: [t3, t2], Page 3: [t1, t0] (crosses after -> stops)
    assert pages_requested == [(2, 1), (2, 2), (2, 3)]


def test_paginate_tournaments_deduplicates_shifted_items_across_pages():
    class ShiftingSource:
        def __init__(self) -> None:
            self.pages = {
                1: [
                    _tournament("t3", "2026-12-10T00:00:00.000Z"),
                    _tournament("t2", "2026-12-09T00:00:00.000Z"),
                ],
                2: [
                    _tournament("t2", "2026-12-09T00:00:00.000Z"),
                    _tournament("t1", "2026-12-08T00:00:00.000Z"),
                ],
                3: [],
            }

        def list_tournaments(self, limit: int, page: int = 1) -> list[dict[str, Any]]:
            return self.pages.get(page, [])[:limit]

        def get_standings(self, tournament_id: str) -> list[dict[str, Any]]:
            return []

        def get_pairings(self, tournament_id: str) -> list[dict[str, Any]]:
            return []

    selected = paginate_tournaments(ShiftingSource(), page_size=2)
    assert [t["id"] for t in selected] == ["t3", "t2", "t1"]


def test_http_tournament_source_passes_page_param_to_api(monkeypatch):
    calls: list[dict[str, Any]] = []

    def fake_fetch_json(url: str, *, params=None, session=None):
        calls.append({"url": url, "params": params})
        return []

    monkeypatch.setattr("scraper.tournament_dataset.fetch_json", fake_fetch_json)

    with HttpTournamentSource(delay=0) as source:
        source.list_tournaments(limit=100, page=3)

    assert calls == [
        {
            "url": "https://play.limitlesstcg.com/api/tournaments",
            "params": {"game": "POCKET", "limit": 100, "page": 3},
        }
    ]


def test_resolve_backfill_after_supports_explicit_date_and_three_month_window():
    assert resolve_backfill_after(after="2026-10-15", reference_date=date(2026, 12, 31)) == (
        "2026-10-15"
    )
    assert resolve_backfill_after(lookback_days=90, reference_date=date(2026, 12, 31)) == (
        "2026-10-02"
    )
    assert resolve_backfill_after(reference_date=date(2026, 12, 31)) is None


def test_build_bronze_frames_preserves_custom_formats_entries_decklists_and_match_states():
    standings_fixture = json.loads((FIXTURES_API / "standings.json").read_text(encoding="utf-8"))
    pairings_fixture = json.loads((FIXTURES_API / "pairings.json").read_text(encoding="utf-8"))

    tournaments = [
        _tournament("t_std", "2026-07-10T23:00:00.000Z", players=45, fmt=None),
        _tournament("t_custom", "2026-07-11T02:00:00.000Z", players=12, fmt="CUSTOM"),
    ]
    custom_standings = [
        {
            "player": "alice",
            "name": "Alice",
            "country": "TW",
            "placing": 1,
            "record": {"wins": 3, "losses": 0, "ties": 1},
            "drop": None,
            "deck": {"id": "pikachu-ex", "name": "Pikachu ex"},
            "decklist": {
                "pokemon": [{"count": 2, "set": "A1", "number": "96", "name": "Pikachu ex"}],
                "trainer": [
                    {"count": 2, "set": "P-A", "number": "7", "name": "Professor's Research"}
                ],
                "energy": ["Lightning"],
            },
        },
        {
            "player": "bob",
            "name": "Bob",
            "country": None,
            "placing": None,
            "record": {"wins": 0, "losses": 2, "ties": 0},
            "drop": 2,
            "deck": None,
            "decklist": None,
        },
        {
            "player": "conquest_p",
            "name": "Conquest",
            "country": "US",
            "placing": 2,
            "record": {"wins": 2, "losses": 1, "ties": 0},
            "drop": None,
            "decks": {"1": {"id": "d1", "name": "Deck 1"}},
            "decklists": {"1": {"pokemon": []}},
        },
    ]
    custom_pairings = [
        {
            "round": 1,
            "phase": 1,
            "table": 1,
            "player1": "alice",
            "player2": "bob",
            "winner": "alice",
        },
        {"round": 2, "phase": 1, "table": 1, "player1": "alice", "player2": "bob", "winner": 0},
        {"round": 3, "phase": 1, "table": None, "player1": "alice", "winner": -1},
        {
            "round": 4,
            "phase": 1,
            "table": 2,
            "player1": "bob",
            "player2": "conquest_p",
            "winner": -1,
        },
        {
            "round": 5,
            "phase": 2,
            "match": "T2-1",
            "player1": "alice",
            "player2": "conquest_p",
            "winner": "alice",
        },
    ]

    frames = build_bronze_tournament_frames(
        tournaments=tournaments,
        standings_by_tournament={"t_std": standings_fixture, "t_custom": custom_standings},
        pairings_by_tournament={"t_std": pairings_fixture, "t_custom": custom_pairings},
    )

    # 1. Tournaments preserve small tournaments and CUSTOM format
    assert len(frames.tournaments) == 2
    formats = dict(
        zip(frames.tournaments["tournament_id"], frames.tournaments["format"], strict=True)
    )
    assert formats["t_custom"] == "CUSTOM"
    assert formats["t_std"] is None

    # 2. Entries preserve every player (45 fixture + 3 custom, incl. undisclosed & multi-deck)
    assert len(frames.entries) == len(standings_fixture) + 3
    std_entries = frames.entries[frames.entries["tournament_id"] == "t_std"]
    # Fixture players submit full 20-card decklists (check champion santymcgoob)
    champ = std_entries[std_entries["player_id"] == "santymcgoob"].iloc[0]
    assert champ["archetype_id"] == "mega-gardevoir-ex-b2-mega-diancie-ex-b3b"
    assert champ["decklist_card_count"] == 20
    assert bool(champ["has_decklist"]) is True
    # Entry cards for santymcgoob sum to 20 and omit non-card 'energy'
    champ_cards = frames.entry_cards[
        (frames.entry_cards["tournament_id"] == "t_std")
        & (frames.entry_cards["player_id"] == "santymcgoob")
    ]
    assert int(champ_cards["count"].sum()) == 20
    # Alice's 'energy' key was ignored while pokemon + trainer cards were preserved
    alice_cards = frames.entry_cards[
        (frames.entry_cards["tournament_id"] == "t_custom")
        & (frames.entry_cards["player_id"] == "alice")
    ]
    assert list(alice_cards["card_category"]) == ["pokemon", "trainer"]
    assert int(alice_cards["count"].sum()) == 4
    # Multi-deck flag preserved without crashing
    conquest = frames.entries[
        (frames.entries["tournament_id"] == "t_custom")
        & (frames.entries["player_id"] == "conquest_p")
    ].iloc[0]
    assert bool(conquest["is_multi_deck"]) is True
    assert bool(conquest["has_decklist"]) is False

    # 3. Matches preserve Swiss/Top Cut phases and win/draw/bye/unplayed statuses
    custom_matches = frames.matches[frames.matches["tournament_id"] == "t_custom"]
    assert list(custom_matches["result_status"]) == ["win", "draw", "bye", "unplayed", "win"]
    assert list(custom_matches["phase"]) == ["swiss", "swiss", "swiss", "swiss", "top_cut"]
    assert custom_matches.iloc[4]["bracket_match"] == "T2-1"
    # Real fixture pairings preserve all 114 rows (byes, ties, unplayed, phase=2 top cut)
    std_matches = frames.matches[frames.matches["tournament_id"] == "t_std"]
    assert len(std_matches) == len(pairings_fixture)
    assert set(std_matches["phase"]) == {"swiss", "top_cut"}
    assert set(std_matches["result_status"]) == {"win", "draw", "bye", "unplayed"}


@pytest.mark.parametrize(
    ("bad_tournaments", "bad_standings", "bad_pairings"),
    [
        # Invalid negative players
        (
            [_tournament("t1", "2026-10-01T00:00:00.000Z", players=-5)],
            {"t1": []},
            {"t1": []},
        ),
        # Invalid date format
        (
            [_tournament("t1", "not-a-date", players=10)],
            {"t1": []},
            {"t1": []},
        ),
        # Invalid card count (<= 0)
        (
            [_tournament("t1", "2026-10-01T00:00:00.000Z", players=10)],
            {
                "t1": [
                    {
                        "player": "alice",
                        "record": {"wins": 1, "losses": 0, "ties": 0},
                        "decklist": {
                            "pokemon": [
                                {"count": 0, "set": "A1", "number": "1", "name": "Bulbasaur"}
                            ]
                        },
                    }
                ]
            },
            {"t1": []},
        ),
        # Invalid winner not matching player1 or player2
        (
            [_tournament("t1", "2026-10-01T00:00:00.000Z", players=10)],
            {"t1": []},
            {
                "t1": [
                    {
                        "round": 1,
                        "phase": 1,
                        "player1": "alice",
                        "player2": "bob",
                        "winner": "intruder",
                    }
                ]
            },
        ),
    ],
)
def test_build_bronze_frames_rejects_malformed_records_with_pandera_error(
    bad_tournaments, bad_standings, bad_pairings
):
    with pytest.raises(BronzeTournamentValidationError):
        build_bronze_tournament_frames(
            tournaments=bad_tournaments,
            standings_by_tournament=bad_standings,
            pairings_by_tournament=bad_pairings,
        )


def _sample_standing(player: str, archetype: str = "pikachu-ex") -> dict[str, Any]:
    return {
        "player": player,
        "name": player.title(),
        "country": "TW",
        "placing": 1,
        "record": {"wins": 1, "losses": 0, "ties": 0},
        "drop": None,
        "deck": {"id": archetype, "name": archetype.replace("-", " ").title()},
        "decklist": {
            "pokemon": [{"count": 2, "set": "A1", "number": "96", "name": "Pikachu ex"}],
            "trainer": [
                {"count": 2, "set": "P-A", "number": "7", "name": "Professor's Research"}
            ],
        },
    }


def _read_partitioned_table(bronze_dir: Path, table_name: str):
    return ds.dataset(
        bronze_dir / table_name, format="parquet", partitioning="hive"
    ).to_table().to_pandas()


def test_collect_tournament_bronze_writes_hive_partitions_and_is_idempotent(tmp_path):
    fetch_calls: list[tuple[str, str]] = []

    class TrackingTournamentSource(InMemoryTournamentSource):
        def get_standings(self, tournament_id: str) -> list[dict[str, Any]]:
            fetch_calls.append(("standings", tournament_id))
            return super().get_standings(tournament_id)

        def get_pairings(self, tournament_id: str) -> list[dict[str, Any]]:
            fetch_calls.append(("pairings", tournament_id))
            return super().get_pairings(tournament_id)

    source = TrackingTournamentSource(
        tournaments=[
            _tournament("t_nov", "2026-11-10T10:00:00.000Z", players=80, fmt=None),
            _tournament("t_oct", "2026-10-15T10:00:00.000Z", players=24, fmt="CUSTOM"),
        ],
        standings={
            "t_oct": [_sample_standing("alice"), _sample_standing("bob", "mewtwo-ex")],
            "t_nov": [_sample_standing("carol")],
        },
        pairings={
            "t_oct": [
                {
                    "round": 1,
                    "phase": 1,
                    "table": 1,
                    "player1": "alice",
                    "player2": "bob",
                    "winner": "alice",
                },
                {
                    "round": 2,
                    "phase": 1,
                    "table": 1,
                    "player1": "alice",
                    "player2": "bob",
                    "winner": 0,
                },
            ],
            "t_nov": [
                {"round": 1, "phase": 1, "table": None, "player1": "carol", "winner": -1},
            ],
        },
    )

    first = collect_tournament_bronze(TournamentBronzeOptions(page_size=1), source, tmp_path)

    assert first.collected_count == 2
    assert first.skipped_count == 0
    assert first.summary.ingested_tournament_ids == ["t_nov", "t_oct"]
    assert first.summary.written_partitions == ["2026-10", "2026-11"]

    oct_files = {
        tbl: tmp_path / tbl / "year_month=2026-10" / "data.parquet"
        for tbl in ("tournaments", "entries", "entry_cards", "matches")
    }
    for path in oct_files.values():
        assert path.exists()

    # Pin historical partition mtimes to an older timestamp to verify zero overwrite
    pinned_ns = 1_700_000_000_000_000_000
    for path in oct_files.values():
        os.utime(path, ns=(pinned_ns, pinned_ns))

    # Re-run on the exact same batch: zero re-fetches, zero duplicates, historical files untouched
    fetch_calls.clear()
    second = collect_tournament_bronze(TournamentBronzeOptions(page_size=1), source, tmp_path)

    assert second.collected_count == 0
    assert second.skipped_count == 2
    assert second.summary.skipped_existing_tournament_ids == ["t_nov", "t_oct"]
    assert second.summary.written_partitions == []
    assert fetch_calls == []
    for path in oct_files.values():
        assert path.stat().st_mtime_ns == pinned_ns

    # Run again with a brand-new December tournament: October partition still untouched
    source.tournaments.insert(
        0, _tournament("t_dec", "2026-12-05T10:00:00.000Z", players=150, fmt=None)
    )
    source.standings["t_dec"] = [_sample_standing("dave")]
    source.pairings["t_dec"] = []

    third = collect_tournament_bronze(TournamentBronzeOptions(page_size=2), source, tmp_path)

    assert third.collected_count == 1
    assert third.skipped_count == 2
    assert third.summary.ingested_tournament_ids == ["t_dec"]
    assert third.summary.written_partitions == ["2026-12"]
    assert fetch_calls == [("standings", "t_dec"), ("pairings", "t_dec")]
    for path in oct_files.values():
        assert path.stat().st_mtime_ns == pinned_ns

    # Read across all 3 Hive partitions via PyArrow dataset with zero duplicates & uniform schema
    tournaments_df = _read_partitioned_table(tmp_path, "tournaments")
    entries_df = _read_partitioned_table(tmp_path, "entries")
    entry_cards_df = _read_partitioned_table(tmp_path, "entry_cards")
    matches_df = _read_partitioned_table(tmp_path, "matches")

    assert sorted(tournaments_df["tournament_id"].tolist()) == ["t_dec", "t_nov", "t_oct"]
    assert len(entries_df) == 4
    assert len(entry_cards_df) == 8
    assert len(matches_df) == 3


def test_collect_tournament_bronze_merges_same_month_incrementally_without_duplicates(tmp_path):
    source = InMemoryTournamentSource(
        tournaments=[_tournament("t1", "2026-10-05T10:00:00.000Z", players=50)],
        standings={"t1": [_sample_standing("alice")]},
        pairings={"t1": []},
    )
    collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    source.tournaments.insert(0, _tournament("t2", "2026-10-20T10:00:00.000Z", players=60))
    source.standings["t2"] = [_sample_standing("bob")]
    source.pairings["t2"] = [
        {"round": 1, "phase": 1, "table": None, "player1": "bob", "winner": -1}
    ]

    result = collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    assert result.collected_count == 1
    assert result.skipped_count == 1
    assert result.summary.written_partitions == ["2026-10"]
    tournaments_df = _read_partitioned_table(tmp_path, "tournaments")
    assert sorted(tournaments_df["tournament_id"].tolist()) == ["t1", "t2"]


def test_collect_tournament_bronze_isolates_fetch_failure_and_reports_it(tmp_path):
    class PartialFailSource(InMemoryTournamentSource):
        def get_pairings(self, tournament_id: str) -> list[dict[str, Any]]:
            if tournament_id == "t_bad":
                raise FetchError("503 service unavailable")
            return super().get_pairings(tournament_id)

    source = PartialFailSource(
        tournaments=[
            _tournament("t_good", "2026-11-02T10:00:00.000Z", players=60),
            _tournament("t_bad", "2026-11-01T10:00:00.000Z", players=60),
        ],
        standings={"t_good": [_sample_standing("alice")], "t_bad": [_sample_standing("bob")]},
        pairings={"t_good": [], "t_bad": []},
    )

    result = collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    assert result.collected_count == 1
    assert result.summary.ingested_tournament_ids == ["t_good"]
    assert result.summary.failed_tournament_ids == ["t_bad"]
    assert len(result.failures) == 1
    assert result.failures[0].item_id == "t_bad"

    tournaments_df = _read_partitioned_table(tmp_path, "tournaments")
    assert tournaments_df["tournament_id"].tolist() == ["t_good"]


def test_collect_tournament_bronze_aborts_all_writes_on_pandera_validation_failure(tmp_path):
    source = InMemoryTournamentSource(
        tournaments=[_tournament("t1", "2026-11-01T10:00:00.000Z", players=60)],
        standings={"t1": [_sample_standing("alice")]},
        pairings={
            "t1": [
                {
                    "round": 1,
                    "phase": 1,
                    "player1": "alice",
                    "player2": "bob",
                    "winner": "unknown_player",
                }
            ]
        },
    )

    with pytest.raises(BronzeTournamentValidationError):
        collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    # Fail-closed: neither tournaments, entries, entry_cards, nor matches should be written
    assert list(tmp_path.rglob("*.parquet")) == []


class _DummyContextSource:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


def test_tournament_cli_bronze_mode_routes_to_bronze_collector(monkeypatch, tmp_path):
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "tournaments",
            "--bronze",
            "--after",
            "2026-10-01",
            "--before",
            "2026-12-31",
            "--page-size",
            "50",
            "--output",
            str(tmp_path),
        ],
    )
    monkeypatch.setattr("scraper.tournament_dataset.HttpTournamentSource", _DummyContextSource)
    monkeypatch.setattr(
        "scraper.bronze_tournaments.collect_tournament_bronze",
        lambda options, source, output: captured.update(options=options, output=output),
    )

    tournament_cli.main()

    assert captured["options"].after == "2026-10-01"
    assert captured["options"].before == "2026-12-31"
    assert captured["options"].lookback_days is None
    assert captured["options"].min_players == 0
    assert captured["options"].max_tournaments is None
    assert captured["options"].page_size == 50
    assert captured["output"] == tmp_path


def test_tournament_cli_bronze_mode_defaults_to_90_day_backfill(monkeypatch):
    captured: dict[str, Any] = {}
    monkeypatch.setattr(sys, "argv", ["tournaments", "--bronze"])
    monkeypatch.setattr("scraper.tournament_dataset.HttpTournamentSource", _DummyContextSource)
    monkeypatch.setattr(
        "scraper.bronze_tournaments.collect_tournament_bronze",
        lambda options, source, output: captured.update(options=options, output=output),
    )

    tournament_cli.main()

    assert captured["options"].after is None
    assert captured["options"].lookback_days == 90
    assert captured["options"].min_players == 0
    assert captured["options"].max_tournaments is None


def test_tournament_cli_bronze_reports_validation_error_cleanly(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["tournaments", "--bronze"])
    monkeypatch.setattr("scraper.tournament_dataset.HttpTournamentSource", _DummyContextSource)

    def fail_validation(options, source, output):
        raise BronzeTournamentValidationError("bad schema column")

    monkeypatch.setattr("scraper.bronze_tournaments.collect_tournament_bronze", fail_validation)

    with pytest.raises(SystemExit) as excinfo:
        tournament_cli.main()

    assert excinfo.value.code == 1
    assert "bad schema column" in capsys.readouterr().out


def test_bronze_tournaments_module_cli_invokes_collector(monkeypatch, tmp_path):
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        sys,
        "argv",
        ["bronze_tournaments", "--lookback-days", "90", "--output", str(tmp_path)],
    )
    monkeypatch.setattr("scraper.tournament_dataset.HttpTournamentSource", _DummyContextSource)
    monkeypatch.setattr(
        bronze_cli,
        "collect_tournament_bronze",
        lambda options, source, output: captured.update(options=options, output=output),
    )

    bronze_cli.main()

    assert captured["options"].lookback_days == 90
    assert captured["output"] == tmp_path


def test_resolve_backfill_after_anchors_lookback_on_before_date():
    assert (
        resolve_backfill_after(before="2026-10-31", lookback_days=90) == "2026-08-02"
    )
    with pytest.raises(ValueError, match="after"):
        resolve_backfill_after(after="2026-11-01", before="2026-10-01")


def test_single_elimination_phase_one_with_bracket_match_is_top_cut():
    frames = build_bronze_tournament_frames(
        tournaments=[_tournament("t_elim", "2026-11-01T00:00:00.000Z", players=8)],
        standings_by_tournament={"t_elim": [_sample_standing("alice"), _sample_standing("bob")]},
        pairings_by_tournament={
            "t_elim": [
                {
                    "round": 1,
                    "phase": 1,
                    "match": "T8-1",
                    "player1": "alice",
                    "player2": "bob",
                    "winner": "alice",
                }
            ]
        },
    )
    assert frames.matches.iloc[0]["phase"] == "top_cut"


@pytest.mark.parametrize(
    ("bad_tournaments", "bad_standings", "bad_pairings"),
    [
        # Invalid winner value on a bye row must not be silently swallowed
        (
            [_tournament("t1", "2026-11-01T00:00:00.000Z", players=8)],
            {"t1": []},
            {"t1": [{"round": 1, "phase": 1, "player1": "alice", "winner": "intruder"}]},
        ),
        # Negative count on duplicate card must not be masked by summing
        (
            [_tournament("t1", "2026-11-01T00:00:00.000Z", players=8)],
            {
                "t1": [
                    {
                        "player": "alice",
                        "record": {"wins": 1, "losses": 0, "ties": 0},
                        "decklist": {
                            "pokemon": [
                                {"count": 2, "set": "A1", "number": "1", "name": "Bulbasaur"},
                                {"count": -1, "set": "A1", "number": "1", "name": "Bulbasaur"},
                            ]
                        },
                    }
                ]
            },
            {"t1": []},
        ),
        # Non-mapping entry row raises BronzeTournamentValidationError (not AttributeError)
        (
            [_tournament("t1", "2026-11-01T00:00:00.000Z", players=8)],
            {"t1": ["not-a-dict"]},  # type: ignore[dict-item]
            {"t1": []},
        ),
    ],
)
def test_build_bronze_frames_rejects_subtle_schema_anomalies(
    bad_tournaments, bad_standings, bad_pairings
):
    with pytest.raises(BronzeTournamentValidationError):
        build_bronze_tournament_frames(
            tournaments=bad_tournaments,
            standings_by_tournament=bad_standings,
            pairings_by_tournament=bad_pairings,
        )


def test_collect_tournament_bronze_writes_tournaments_last_for_crash_safe_retry(
    tmp_path, monkeypatch
):
    source = InMemoryTournamentSource(
        tournaments=[_tournament("t1", "2026-11-01T10:00:00.000Z", players=32)],
        standings={"t1": [_sample_standing("alice"), _sample_standing("bob", "mewtwo-ex")]},
        pairings={
            "t1": [
                {
                    "round": 1,
                    "phase": 1,
                    "table": 1,
                    "player1": "alice",
                    "player2": "bob",
                    "winner": "alice",
                }
            ]
        },
    )

    real_write = bronze_cli._write_partition_parquet_atomic
    write_order: list[str] = []

    def fail_on_tournaments(table_name, frame, path, *, already_validated=False):
        write_order.append(table_name)
        if table_name == "tournaments":
            raise OSError("simulated disk interruption")
        return real_write(table_name, frame, path, already_validated=already_validated)

    monkeypatch.setattr(bronze_cli, "_write_partition_parquet_atomic", fail_on_tournaments)
    with pytest.raises(OSError, match="simulated disk interruption"):
        collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    # Child tables wrote before tournaments (commit marker), so retry re-ingests cleanly!
    assert write_order == ["entries", "entry_cards", "matches", "tournaments"]
    assert not (tmp_path / "tournaments" / "year_month=2026-11" / "data.parquet").exists()

    monkeypatch.setattr(bronze_cli, "_write_partition_parquet_atomic", real_write)
    recovered = collect_tournament_bronze(TournamentBronzeOptions(), source, tmp_path)

    assert recovered.collected_count == 1
    assert recovered.summary.ingested_tournament_ids == ["t1"]
    assert len(_read_partitioned_table(tmp_path, "entries")) == 2
    assert len(_read_partitioned_table(tmp_path, "entry_cards")) == 4
    assert len(_read_partitioned_table(tmp_path, "matches")) == 1
