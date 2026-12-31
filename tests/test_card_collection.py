"""Card catalog collection through its public workflow seam."""

import json
from pathlib import Path

import pytest

from scraper import card_catalog
from scraper.card_catalog import (
    CardCollectionOptions,
    CollectionError,
    CollectionInterrupted,
    HttpCardSource,
    InMemoryCardSource,
    collect_card_catalog,
)
from scraper.config import CARDS_INDEX_URL
from scraper.fetch import FetchError
from scraper.models import CARD_KEYS, CardSchema

FIXTURES = Path(__file__).parent / "fixtures"

INDEX_HTML = """
<table>
  <tr><th>Set</th><th>Date</th><th>Cards</th></tr>
  <tr>
    <td><a href="/cards/A1">Genetic Apex A1</a></td>
    <td>30 Oct 24</td><td>286</td>
  </tr>
</table>
"""

SET_HTML = """
<div>
  <a href="/cards/A1/1">Bulbasaur</a>
  <a href="/decks/A1">not a card</a>
</div>
"""


def _source():
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    return InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex"}],
        card_urls={"A1": [url]},
        card_pages={url: html},
    )


def test_clean_run_overwrites_stale_failure_artifact(tmp_path):
    failure_path = tmp_path / "failed_urls.json"
    failure_path.write_text('["old-failure"]', encoding="utf-8")

    result = collect_card_catalog(
        CardCollectionOptions(resume=False), _source(), tmp_path
    )

    assert result.collected_count == 1
    assert result.failures == []
    assert json.loads(failure_path.read_text(encoding="utf-8")) == []
    assert isinstance(result.summary.cards[0], CardSchema)
    assert set(result.summary.cards[0]) == set(CARD_KEYS)


class TrackingSession:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_http_source_closes_only_an_internally_created_session(monkeypatch):
    created = TrackingSession()
    monkeypatch.setattr("scraper.card_catalog.requests.Session", lambda: created)

    internal = HttpCardSource(delay=0)
    internal.close()
    assert created.closed is True

    supplied = TrackingSession()
    external = HttpCardSource(session=supplied, delay=0)
    external.close()
    assert supplied.closed is False


def test_resume_uses_checkpoint_without_refetching_card(tmp_path):
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    existing = {
        "url": url,
        "set_id": "A1",
        "number": "1",
        "name": "Existing",
        "card_type": "pokemon",
    }
    (tmp_path / "cards.checkpoint.json").write_text(
        json.dumps([existing]), encoding="utf-8"
    )
    source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex"}],
        card_urls={"A1": [url]},
        card_pages={},
    )

    result = collect_card_catalog(CardCollectionOptions(), source, tmp_path)

    assert [card.url for card in result.summary.cards] == [url]
    assert result.summary.cards[0].name == "Existing"
    assert result.collected_count == 0
    assert result.skipped_count == 1


def test_malformed_checkpoint_raises_clear_collection_error(tmp_path):
    (tmp_path / "cards.checkpoint.json").write_text("not-json", encoding="utf-8")

    with pytest.raises(CollectionError, match="malformed checkpoint"):
        collect_card_catalog(CardCollectionOptions(), _source(), tmp_path)


def test_card_failure_is_reported_without_discarding_success(tmp_path):
    good_url = "https://pocket.limitlesstcg.com/cards/A1/1"
    bad_url = "https://pocket.limitlesstcg.com/cards/A1/2"
    source = _source()
    source.card_urls["A1"] = [good_url, bad_url]
    source.card_pages[bad_url] = FetchError("unavailable")

    result = collect_card_catalog(
        CardCollectionOptions(resume=False), source, tmp_path
    )

    assert result.collected_count == 1
    assert result.skipped_count == 0
    assert [failure.item_id for failure in result.failures] == [bad_url]
    assert [card["url"] for card in result.summary.cards] == [good_url]


def _two_card_source_interrupting_on_second():
    """A source that yields one card, then is interrupted by the operator."""
    good_url = "https://pocket.limitlesstcg.com/cards/A1/1"
    interrupted_url = "https://pocket.limitlesstcg.com/cards/A1/2"
    source = _source()
    source.card_urls["A1"] = [good_url, interrupted_url]
    source.card_pages[interrupted_url] = KeyboardInterrupt()
    return source, good_url


def test_fresh_run_interrupt_keeps_canonical_checkpoint_intact(tmp_path):
    checkpoint_path = tmp_path / "cards.checkpoint.json"
    complete_catalog = [{"url": "https://example.test/old", "name": "Complete"}]
    checkpoint_path.write_text(json.dumps(complete_catalog), encoding="utf-8")
    source, good_url = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted):
        collect_card_catalog(
            CardCollectionOptions(resume=False, save_every=1), source, tmp_path
        )

    assert json.loads(checkpoint_path.read_text(encoding="utf-8")) == complete_catalog
    staged = json.loads(
        (tmp_path / "cards.fresh.checkpoint.json").read_text(encoding="utf-8")
    )
    assert [card["url"] for card in staged] == [good_url]


def test_interrupt_leaves_published_catalog_untouched(tmp_path):
    output_path = tmp_path / "cards.json"
    published = [{"url": "https://example.test/published", "name": "Published"}]
    output_path.write_text(json.dumps(published), encoding="utf-8")
    source, _ = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted):
        collect_card_catalog(
            CardCollectionOptions(resume=False), source, tmp_path
        )

    assert json.loads(output_path.read_text(encoding="utf-8")) == published


def test_resume_run_interrupt_flushes_progress_to_checkpoint(tmp_path):
    checkpoint_path = tmp_path / "cards.checkpoint.json"
    source, good_url = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted):
        collect_card_catalog(CardCollectionOptions(), source, tmp_path)

    flushed = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert [card["url"] for card in flushed] == [good_url]


def test_interrupt_error_reports_recovery_location(tmp_path):
    source, _ = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(
            CardCollectionOptions(resume=False), source, tmp_path
        )

    assert excinfo.value.collected_count == 1
    assert excinfo.value.progress_path == tmp_path / "cards.fresh.checkpoint.json"
    assert "cards.fresh.checkpoint.json" in str(excinfo.value)


def test_completed_fresh_run_promotes_and_clears_staging_checkpoint(tmp_path):
    result = collect_card_catalog(
        CardCollectionOptions(resume=False, save_every=1), _source(), tmp_path
    )

    assert not (tmp_path / "cards.fresh.checkpoint.json").exists()
    promoted = json.loads(
        (tmp_path / "cards.checkpoint.json").read_text(encoding="utf-8")
    )
    assert len(promoted) == 1
    assert result.artifacts["checkpoint"] == tmp_path / "cards.checkpoint.json"

class InterruptingSetsSource:
    """A source interrupted while it is still listing sets."""

    def list_sets(self):
        raise KeyboardInterrupt()

    def list_card_urls(self, set_id):
        raise AssertionError("must not reach set pages")

    def get_card_page(self, url):
        raise AssertionError("must not reach card pages")


def test_interrupt_while_listing_sets_is_reported_as_collection_interrupt(tmp_path):
    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(
            CardCollectionOptions(resume=False), InterruptingSetsSource(), tmp_path
        )

    assert excinfo.value.collected_count == 0
    assert excinfo.value.progress_path is None
    assert list(tmp_path.iterdir()) == []


def test_interrupt_flushes_progress_before_any_periodic_save(tmp_path):
    source, good_url = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted):
        collect_card_catalog(CardCollectionOptions(resume=False), source, tmp_path)

    staged = json.loads(
        (tmp_path / "cards.fresh.checkpoint.json").read_text(encoding="utf-8")
    )
    assert [card["url"] for card in staged] == [good_url]


def test_interrupt_reports_failures_seen_so_far(tmp_path):
    failing_url = "https://pocket.limitlesstcg.com/cards/A1/3"
    source, _ = _two_card_source_interrupting_on_second()
    source.card_urls["A1"] = [failing_url] + source.card_urls["A1"]
    source.card_pages[failing_url] = FetchError("unavailable")
    messages = []

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(
            CardCollectionOptions(resume=False), source, tmp_path, log=messages.append
        )

    assert excinfo.value.failure_count == 1
    assert "1 failure(s)" in messages[-1]
    assert not (tmp_path / "failed_urls.json").exists()


def test_publish_refuses_to_shrink_an_existing_catalog(tmp_path):
    output_path = tmp_path / "cards.json"
    published = [
        {"url": f"https://example.test/{index}", "name": "Complete"}
        for index in range(5)
    ]
    output_path.write_text(json.dumps(published), encoding="utf-8")

    with pytest.raises(CollectionError, match="refusing to shrink"):
        collect_card_catalog(CardCollectionOptions(resume=False), _source(), tmp_path)

    assert json.loads(output_path.read_text(encoding="utf-8")) == published
    assert not (tmp_path / "cards.checkpoint.json").exists()
    staged = json.loads(
        (tmp_path / "cards.fresh.checkpoint.json").read_text(encoding="utf-8")
    )
    assert len(staged) == 1


def test_publish_accepts_a_catalog_that_does_not_shrink(tmp_path):
    output_path = tmp_path / "cards.json"
    output_path.write_text('[{"url": "https://example.test/0"}]', encoding="utf-8")

    result = collect_card_catalog(
        CardCollectionOptions(resume=False), _source(), tmp_path
    )

    assert result.collected_count == 1
    assert len(json.loads(output_path.read_text(encoding="utf-8"))) == 1


def test_successful_run_clears_a_stale_staging_checkpoint(tmp_path):
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    staging_path = tmp_path / "cards.fresh.checkpoint.json"
    staging_path.write_text('[{"url": "stale", "name": "Stale"}]', encoding="utf-8")
    checkpoint_path = tmp_path / "cards.checkpoint.json"
    checkpoint_path.write_text(
        json.dumps(
            [
                {
                    "url": url,
                    "set_id": "A1",
                    "number": "1",
                    "name": "Existing",
                    "card_type": "pokemon",
                }
            ]
        ),
        encoding="utf-8",
    )
    source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex"}],
        card_urls={"A1": [url]},
        card_pages={},
    )

    collect_card_catalog(CardCollectionOptions(), source, tmp_path)

    assert not staging_path.exists()
    assert len(json.loads(checkpoint_path.read_text(encoding="utf-8"))) == 1


def test_write_failure_leaves_the_previous_artifact_intact(tmp_path, monkeypatch):
    target = tmp_path / "cards.json"
    previous = [{"url": "https://example.test/keep", "name": "Keep"}]
    target.write_text(json.dumps(previous), encoding="utf-8")

    def failing_replace(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(card_catalog.os, "replace", failing_replace)

    with pytest.raises(OSError):
        card_catalog._write_json(target, [{"url": "https://example.test/new"}])

    assert json.loads(target.read_text(encoding="utf-8")) == previous

def _failing_source():
    """A source whose every card fetch fails."""
    source = _source()
    for url in source.card_urls["A1"]:
        source.card_pages[url] = FetchError("unavailable")
    return source


def test_unreadable_catalog_blocks_publishing_instead_of_assuming_zero(tmp_path):
    output_path = tmp_path / "cards.json"
    output_path.write_text("{truncated", encoding="utf-8")

    with pytest.raises(CollectionError, match="cannot read"):
        collect_card_catalog(CardCollectionOptions(resume=False), _source(), tmp_path)

    assert output_path.read_text(encoding="utf-8") == "{truncated"


def test_catalog_floor_falls_back_to_the_checkpoint(tmp_path):
    checkpoint_path = tmp_path / "cards.checkpoint.json"
    checkpoint_path.write_text(
        json.dumps(
            [
                {"url": f"https://example.test/{index}", "name": "Complete"}
                for index in range(5)
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(CollectionError, match="refusing to shrink"):
        collect_card_catalog(CardCollectionOptions(resume=False), _source(), tmp_path)

    assert len(json.loads(checkpoint_path.read_text(encoding="utf-8"))) == 5
    assert not (tmp_path / "cards.json").exists()


def test_refusal_names_the_override_flag(tmp_path):
    (tmp_path / "cards.json").write_text(
        json.dumps([{"url": "https://example.test/0"}, {"url": "https://example.test/1"}]),
        encoding="utf-8",
    )

    with pytest.raises(CollectionError, match="--allow-shrink"):
        collect_card_catalog(CardCollectionOptions(resume=False), _source(), tmp_path)


def test_unreadable_checkpoint_does_not_block_a_fresh_rebuild(tmp_path):
    (tmp_path / "cards.checkpoint.json").write_text("{truncated", encoding="utf-8")
    messages = []

    result = collect_card_catalog(
        CardCollectionOptions(resume=False), _source(), tmp_path, log=messages.append
    )

    assert result.collected_count == 1
    assert len(json.loads((tmp_path / "cards.json").read_text(encoding="utf-8"))) == 1
    assert any("unreadable checkpoint" in message for message in messages)


def test_an_empty_result_is_never_published(tmp_path):
    with pytest.raises(CollectionError, match="refusing to publish an empty catalog"):
        collect_card_catalog(
            CardCollectionOptions(resume=False), _failing_source(), tmp_path
        )

    assert not (tmp_path / "cards.json").exists()
    assert not (tmp_path / "cards.checkpoint.json").exists()


def test_allow_shrink_publishes_a_smaller_catalog(tmp_path):
    output_path = tmp_path / "cards.json"
    output_path.write_text(
        json.dumps(
            [
                {"url": f"https://example.test/{index}", "name": "Complete"}
                for index in range(5)
            ]
        ),
        encoding="utf-8",
    )

    result = collect_card_catalog(
        CardCollectionOptions(resume=False, allow_shrink=True), _source(), tmp_path
    )

    assert result.collected_count == 1
    assert len(json.loads(output_path.read_text(encoding="utf-8"))) == 1
    assert not (tmp_path / "cards.fresh.checkpoint.json").exists()


def test_allow_shrink_does_not_license_an_empty_catalog(tmp_path):
    with pytest.raises(CollectionError, match="refusing to publish an empty catalog"):
        collect_card_catalog(
            CardCollectionOptions(resume=False, allow_shrink=True),
            _failing_source(),
            tmp_path,
        )


def test_interrupted_fresh_progress_is_marked_unresumable(tmp_path):
    source, _ = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(CardCollectionOptions(resume=False), source, tmp_path)

    assert excinfo.value.resumable is False


def test_interrupted_resume_progress_is_marked_resumable(tmp_path):
    source, _ = _two_card_source_interrupting_on_second()

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(CardCollectionOptions(), source, tmp_path)

    assert excinfo.value.resumable is True

def test_refusal_persists_progress_so_a_rerun_need_not_refetch(tmp_path):
    (tmp_path / "cards.json").write_text(
        json.dumps(
            [
                {"url": f"https://example.test/{index}", "name": "Complete"}
                for index in range(3)
            ]
        ),
        encoding="utf-8",
    )
    url = "https://pocket.limitlesstcg.com/cards/A1/1"

    with pytest.raises(CollectionError, match="refusing to shrink"):
        collect_card_catalog(CardCollectionOptions(), _source(), tmp_path)

    checkpoint = json.loads(
        (tmp_path / "cards.checkpoint.json").read_text(encoding="utf-8")
    )
    assert [card["url"] for card in checkpoint] == [url]

    # A source that can no longer serve any page: the re-run must be satisfied
    # by the checkpoint alone, proving the refusal cost no repeated fetches.
    offline = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex"}],
        card_urls={"A1": [url]},
        card_pages={},
    )
    result = collect_card_catalog(
        CardCollectionOptions(allow_shrink=True), offline, tmp_path
    )

    assert result.collected_count == 0
    assert result.skipped_count == 1
    assert len(json.loads((tmp_path / "cards.json").read_text(encoding="utf-8"))) == 1

def test_only_set_collects_just_that_set(tmp_path):
    source = _source()
    source.sets.append({"set_id": "A2", "name": "Mythical Island"})
    source.card_urls["A2"] = ["https://pocket.limitlesstcg.com/cards/A2/1"]

    result = collect_card_catalog(
        CardCollectionOptions(resume=False, only_set="A1"), source, tmp_path
    )

    assert result.collected_count == 1
    assert [card["url"] for card in result.summary.cards] == [
        "https://pocket.limitlesstcg.com/cards/A1/1"
    ]


def test_test_mode_collects_only_the_first_two_sets(tmp_path):
    source = _source()
    html = source.card_pages["https://pocket.limitlesstcg.com/cards/A1/1"]
    for index in (2, 3):
        set_id = f"A{index}"
        url = f"https://pocket.limitlesstcg.com/cards/{set_id}/1"
        source.sets.append({"set_id": set_id, "name": f"Set {set_id}"})
        source.card_urls[set_id] = [url]
        source.card_pages[url] = html

    result = collect_card_catalog(
        CardCollectionOptions(resume=False, test_mode=True), source, tmp_path
    )

    assert result.collected_count == 2
    assert sorted(card["url"] for card in result.summary.cards) == [
        "https://pocket.limitlesstcg.com/cards/A1/1",
        "https://pocket.limitlesstcg.com/cards/A2/1",
    ]


def test_an_unreachable_set_page_is_reported_without_losing_other_sets(tmp_path):
    source = _source()
    source.sets.append({"set_id": "A2", "name": "Mythical Island"})

    class UnreachableSetPage(InMemoryCardSource):
        def list_card_urls(self, set_id):
            if set_id == "A2":
                raise FetchError("set page unavailable")
            return super().list_card_urls(set_id)

    result = collect_card_catalog(
        CardCollectionOptions(resume=False),
        UnreachableSetPage(
            sets=source.sets,
            card_urls=source.card_urls,
            card_pages=source.card_pages,
        ),
        tmp_path,
    )

    assert result.collected_count == 1
    assert [failure.item_id for failure in result.failures] == ["A2 (set page)"]
    assert json.loads(
        (tmp_path / "failed_urls.json").read_text(encoding="utf-8")
    ) == ["A2 (set page)"]


def test_a_checkpoint_that_is_not_a_list_is_rejected(tmp_path):
    (tmp_path / "cards.checkpoint.json").write_text(
        '{"url": "not-a-list"}', encoding="utf-8"
    )

    with pytest.raises(CollectionError, match="malformed checkpoint"):
        collect_card_catalog(CardCollectionOptions(), _source(), tmp_path)


def test_a_catalog_that_is_not_a_list_blocks_publishing(tmp_path):
    output_path = tmp_path / "cards.json"
    output_path.write_text('{"cards": []}', encoding="utf-8")

    with pytest.raises(CollectionError, match="expected a list"):
        collect_card_catalog(CardCollectionOptions(resume=False), _source(), tmp_path)

    assert output_path.read_text(encoding="utf-8") == '{"cards": []}'

class RecordingFetch:
    """Stands in for ``fetch_html``, recording what the source asked for."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages
        self.requested: list[str] = []

    def __call__(self, url: str, session=None) -> str:
        self.requested.append(url)
        return self.pages[url]


def test_http_source_reads_the_set_index(monkeypatch):
    fetch = RecordingFetch({CARDS_INDEX_URL: INDEX_HTML})
    monkeypatch.setattr("scraper.fetch.fetch_html", fetch)

    with HttpCardSource(session=object(), delay=0) as source:
        sets = source.list_sets()

    assert fetch.requested == [CARDS_INDEX_URL]
    assert [item["set_id"] for item in sets] == ["A1"]


def test_http_source_reads_a_set_page(monkeypatch):
    fetch = RecordingFetch({f"{CARDS_INDEX_URL}/A1": SET_HTML})
    monkeypatch.setattr("scraper.fetch.fetch_html", fetch)

    with HttpCardSource(session=object(), delay=0) as source:
        urls = source.list_card_urls("A1")

    assert fetch.requested == [f"{CARDS_INDEX_URL}/A1"]
    assert urls == ["https://pocket.limitlesstcg.com/cards/A1/1"]


def test_http_source_rate_limits_between_card_pages(monkeypatch):
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    monkeypatch.setattr("scraper.fetch.fetch_html", RecordingFetch({url: html}))
    slept = []
    monkeypatch.setattr(card_catalog.time, "sleep", slept.append)

    with HttpCardSource(session=object(), delay=0.25) as source:
        page = source.get_card_page(url)

    assert page == html
    assert slept == [0.25]


def test_http_source_skips_the_delay_when_it_is_disabled(monkeypatch):
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    monkeypatch.setattr("scraper.fetch.fetch_html", RecordingFetch({url: html}))
    slept = []
    monkeypatch.setattr(card_catalog.time, "sleep", slept.append)

    with HttpCardSource(session=object(), delay=0) as source:
        source.get_card_page(url)

    assert slept == []


def test_publish_writes_bronze_cards_parquet_with_set_release_date(tmp_path):
    import pandas as pd

    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    source = InMemoryCardSource(
        sets=[
            {
                "set_id": "A1",
                "name": "Genetic Apex",
                "release_date": "30 Oct 24",
                "card_count": 286,
            }
        ],
        card_urls={"A1": [url]},
        card_pages={url: html},
    )

    result = collect_card_catalog(
        CardCollectionOptions(resume=False), source, tmp_path
    )

    parquet_path = tmp_path / "bronze" / "cards.parquet"
    assert result.artifacts["bronze_cards"] == parquet_path
    assert parquet_path.exists()
    assert not (tmp_path / "bronze" / "cards.parquet.tmp").exists()

    frame = pd.read_parquet(parquet_path)
    assert len(frame) == 1
    row = frame.iloc[0]
    assert row["url"] == url
    assert row["set_id"] == "A1"
    assert row["number"] == "1"
    assert row["name"] == "Bulbasaur"
    assert row["card_type"] == "pokemon"
    assert row["hp"] == 70
    assert row["set_release_date"] == "2024-10-30"
    assert row["set_card_count"] == 286


def test_publish_aborts_without_modifying_artifacts_when_pandera_rejects_data(tmp_path):
    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    published_catalog = tmp_path / "cards.json"
    published_catalog.write_text(
        json.dumps(
            [
                {
                    "url": url,
                    "set_id": "A1",
                    "number": "1",
                    "name": "Existing",
                    "card_type": "pokemon",
                }
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "cards.checkpoint.json").write_text(
        json.dumps(
            [
                {
                    "url": url,
                    "set_id": "A1",
                    "number": "1",
                    "name": "Corrupted",
                    "card_type": "pokemon",
                    "hp": -50,
                }
            ]
        ),
        encoding="utf-8",
    )
    source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"}],
        card_urls={"A1": [url]},
        card_pages={},
    )

    with pytest.raises(CollectionError, match="Bronze Card Print"):
        collect_card_catalog(CardCollectionOptions(), source, tmp_path)

    assert not (tmp_path / "bronze" / "cards.parquet").exists()
    assert json.loads(published_catalog.read_text(encoding="utf-8"))[0]["name"] == "Existing"


def _card_dict(set_id: str, number: str, name: str = "Bulbasaur") -> dict:
    return {
        "url": f"https://pocket.limitlesstcg.com/cards/{set_id}/{number}",
        "set_id": set_id,
        "number": number,
        "name": name,
        "card_type": "pokemon",
        "hp": 70,
        "retreat_cost": 1,
    }


def test_publish_refuses_when_established_set_disappears_even_if_total_grows(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing = [
        _card_dict("A1", "1"),
        _card_dict("P-A", "1"),
    ]
    catalog_path = tmp_path / "cards.json"
    catalog_path.write_text(json.dumps(existing), encoding="utf-8")

    # Total grows from 2 -> 3, but P-A vanished!
    urls_a1 = ["https://pocket.limitlesstcg.com/cards/A1/1"]
    urls_b1 = [
        "https://pocket.limitlesstcg.com/cards/B1/1",
        "https://pocket.limitlesstcg.com/cards/B1/2",
    ]
    source = InMemoryCardSource(
        sets=[
            {"set_id": "B1", "name": "Mega Rising", "release_date": "30 Oct 25"},
            {"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"},
        ],
        card_urls={"B1": urls_b1, "A1": urls_a1},
        card_pages={url: html for url in urls_a1 + urls_b1},
    )

    with pytest.raises(CollectionError, match="P-A"):
        collect_card_catalog(CardCollectionOptions(resume=False), source, tmp_path)

    assert json.loads(catalog_path.read_text(encoding="utf-8")) == existing
    assert not (tmp_path / "bronze" / "cards.parquet").exists()


def test_publish_refuses_when_established_set_shrinks_even_if_total_grows(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing = [
        _card_dict("A1a", "1"),
        _card_dict("A1a", "2"),
    ]
    catalog_path = tmp_path / "cards.json"
    catalog_path.write_text(json.dumps(existing), encoding="utf-8")

    # Total grows from 2 -> 3, but A1a shrank from 2 -> 1!
    urls_a1a = ["https://pocket.limitlesstcg.com/cards/A1a/1"]
    urls_b1 = [
        "https://pocket.limitlesstcg.com/cards/B1/1",
        "https://pocket.limitlesstcg.com/cards/B1/2",
    ]
    source = InMemoryCardSource(
        sets=[
            {"set_id": "B1", "name": "Mega Rising", "release_date": "30 Oct 25"},
            {"set_id": "A1a", "name": "Mythical Island", "release_date": "17 Dec 24"},
        ],
        card_urls={"B1": urls_b1, "A1a": urls_a1a},
        card_pages={url: html for url in urls_a1a + urls_b1},
    )

    with pytest.raises(CollectionError, match="A1a"):
        collect_card_catalog(CardCollectionOptions(resume=False), source, tmp_path)

    assert json.loads(catalog_path.read_text(encoding="utf-8")) == existing
    assert not (tmp_path / "bronze" / "cards.parquet").exists()


def test_allow_shrink_overrides_per_set_completeness_guard(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing = [
        _card_dict("A1", "1"),
        _card_dict("P-A", "1"),
    ]
    catalog_path = tmp_path / "cards.json"
    catalog_path.write_text(json.dumps(existing), encoding="utf-8")

    urls_b1 = [
        "https://pocket.limitlesstcg.com/cards/B1/1",
        "https://pocket.limitlesstcg.com/cards/B1/2",
    ]
    source = InMemoryCardSource(
        sets=[{"set_id": "B1", "name": "Mega Rising", "release_date": "30 Oct 25"}],
        card_urls={"B1": urls_b1},
        card_pages={url: html for url in urls_b1},
    )

    result = collect_card_catalog(
        CardCollectionOptions(resume=False, allow_shrink=True), source, tmp_path
    )

    assert result.collected_count == 2
    assert {card.set_id for card in result.summary.cards} == {"B1"}


def test_incremental_mode_fetches_only_new_sets_and_missing_cards_and_is_idempotent(
    tmp_path,
):
    import pandas as pd

    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing_a1a_1 = _card_dict("A1a", "1", name="Exeggcute Existing")
    (tmp_path / "cards.json").write_text(
        json.dumps([existing_a1a_1]), encoding="utf-8"
    )

    url_a1a_1 = existing_a1a_1["url"]
    url_a1a_2 = "https://pocket.limitlesstcg.com/cards/A1a/2"
    url_a1_1 = "https://pocket.limitlesstcg.com/cards/A1/1"
    url_pa_1 = "https://pocket.limitlesstcg.com/cards/P-A/1"

    # Intentionally omit url_a1a_1 from card_pages: refetching it would fail with KeyError.
    source = InMemoryCardSource(
        sets=[
            {"set_id": "A1a", "name": "Mythical Island", "release_date": "17 Dec 24"},
            {"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"},
            {"set_id": "P-A", "name": "Promo-A", "release_date": ""},
        ],
        card_urls={
            "A1a": [url_a1a_1, url_a1a_2],
            "A1": [url_a1_1],
            "P-A": [url_pa_1],
        },
        card_pages={
            url_a1a_2: html,
            url_a1_1: html,
            url_pa_1: html,
        },
    )

    first = collect_card_catalog(
        CardCollectionOptions(incremental=True), source, tmp_path
    )

    assert first.collected_count == 3
    assert first.skipped_count == 1
    assert {card.set_id for card in first.summary.cards} == {"A1a", "A1", "P-A"}
    by_url = {card.url: card for card in first.summary.cards}
    assert by_url[url_a1a_1].name == "Exeggcute Existing"

    first_json = (tmp_path / "cards.json").read_text(encoding="utf-8")
    first_parquet = pd.read_parquet(tmp_path / "bronze" / "cards.parquet")

    # Second run with zero card pages available must be a no-op and identical.
    offline = InMemoryCardSource(
        sets=source.sets,
        card_urls=source.card_urls,
        card_pages={},
    )
    second = collect_card_catalog(
        CardCollectionOptions(incremental=True), offline, tmp_path
    )

    assert second.collected_count == 0
    assert second.skipped_count == 4
    assert (tmp_path / "cards.json").read_text(encoding="utf-8") == first_json
    second_parquet = pd.read_parquet(tmp_path / "bronze" / "cards.parquet")
    pd.testing.assert_frame_equal(first_parquet, second_parquet)


def test_incremental_only_set_preserves_other_established_sets(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing_b1 = _card_dict("B1", "1", name="Existing B1")
    (tmp_path / "cards.json").write_text(json.dumps([existing_b1]), encoding="utf-8")

    url_a1_1 = "https://pocket.limitlesstcg.com/cards/A1/1"
    source = InMemoryCardSource(
        sets=[
            {"set_id": "B1", "name": "Mega Rising", "release_date": "30 Oct 25"},
            {"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"},
        ],
        card_urls={"B1": [existing_b1["url"]], "A1": [url_a1_1]},
        card_pages={url_a1_1: html},
    )

    result = collect_card_catalog(
        CardCollectionOptions(incremental=True, only_set="A1"), source, tmp_path
    )

    assert result.collected_count == 1
    assert {card.set_id for card in result.summary.cards} == {"B1", "A1"}


def test_concurrent_collection_preserves_order_and_reports_failures(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    urls = [f"https://pocket.limitlesstcg.com/cards/A1/{i}" for i in range(1, 7)]
    bad_url = urls[2]
    pages: dict[str, str | BaseException] = {url: html for url in urls}
    pages[bad_url] = FetchError("temporary error")

    source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"}],
        card_urls={"A1": urls},
        card_pages=pages,
    )

    result = collect_card_catalog(
        CardCollectionOptions(resume=False, concurrency=3, save_every=2),
        source,
        tmp_path,
    )

    assert result.collected_count == 5
    assert [f.item_id for f in result.failures] == [bad_url]
    assert [card.url for card in result.summary.cards] == [u for u in urls if u != bad_url]


def test_collection_options_rejects_non_positive_concurrency():
    with pytest.raises(ValueError, match="concurrency"):
        CardCollectionOptions(concurrency=0)


def test_http_source_closes_sessions_created_across_worker_threads(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    created_sessions: list[TrackingSession] = []

    def make_session():
        sess = TrackingSession()
        created_sessions.append(sess)
        return sess

    url = "https://pocket.limitlesstcg.com/cards/A1/1"
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    monkeypatch.setattr("scraper.card_catalog.requests.Session", make_session)
    monkeypatch.setattr("scraper.fetch.fetch_html", RecordingFetch({url: html}))

    with HttpCardSource(delay=0) as source, ThreadPoolExecutor(max_workers=2) as pool:
        pages = list(pool.map(source.get_card_page, [url, url, url, url]))

    assert pages == [html] * 4
    assert len(created_sessions) >= 2
    assert all(sess.closed for sess in created_sessions)


def test_refused_per_set_publish_preserves_existing_bronze_parquet(tmp_path):
    import pandas as pd

    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    urls_initial = [
        "https://pocket.limitlesstcg.com/cards/A1/1",
        "https://pocket.limitlesstcg.com/cards/P-A/1",
    ]
    initial_source = InMemoryCardSource(
        sets=[
            {"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"},
            {"set_id": "P-A", "name": "Promo-A", "release_date": ""},
        ],
        card_urls={"A1": [urls_initial[0]], "P-A": [urls_initial[1]]},
        card_pages={url: html for url in urls_initial},
    )
    collect_card_catalog(CardCollectionOptions(resume=False), initial_source, tmp_path)
    original_parquet = pd.read_parquet(tmp_path / "bronze" / "cards.parquet")

    # Now attempt a fresh run where P-A vanished while B1 grew total to 3.
    urls_b1 = [
        "https://pocket.limitlesstcg.com/cards/B1/1",
        "https://pocket.limitlesstcg.com/cards/B1/2",
    ]
    shrinking_source = InMemoryCardSource(
        sets=[
            {"set_id": "B1", "name": "Mega Rising", "release_date": "30 Oct 25"},
            {"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"},
        ],
        card_urls={"B1": urls_b1, "A1": [urls_initial[0]]},
        card_pages={url: html for url in urls_b1 + [urls_initial[0]]},
    )

    with pytest.raises(CollectionError, match="P-A"):
        collect_card_catalog(
            CardCollectionOptions(resume=False), shrinking_source, tmp_path
        )

    preserved_parquet = pd.read_parquet(tmp_path / "bronze" / "cards.parquet")
    pd.testing.assert_frame_equal(preserved_parquet, original_parquet)


def test_incremental_resume_after_interrupt_skips_catalog_and_checkpoint_cards(tmp_path):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    existing = _card_dict("A1", "1", name="Existing A1")
    (tmp_path / "cards.json").write_text(json.dumps([existing]), encoding="utf-8")

    url_a1_2 = "https://pocket.limitlesstcg.com/cards/A1/2"
    url_a1_3 = "https://pocket.limitlesstcg.com/cards/A1/3"
    interrupting_source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"}],
        card_urls={"A1": [existing["url"], url_a1_2, url_a1_3]},
        card_pages={url_a1_2: html, url_a1_3: KeyboardInterrupt()},
    )

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(
            CardCollectionOptions(incremental=True), interrupting_source, tmp_path
        )

    assert excinfo.value.collected_count == 1
    assert excinfo.value.resumable is True
    assert len(json.loads((tmp_path / "cards.json").read_text(encoding="utf-8"))) == 1

    # Resume incremental run: only url_a1_3 should be fetched.
    resume_source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"}],
        card_urls={"A1": [existing["url"], url_a1_2, url_a1_3]},
        card_pages={url_a1_3: html},
    )
    result = collect_card_catalog(
        CardCollectionOptions(incremental=True), resume_source, tmp_path
    )

    assert result.collected_count == 1
    assert result.skipped_count == 2
    assert len(result.summary.cards) == 3


def test_concurrent_interrupt_flushes_completed_progress_without_touching_catalog(
    tmp_path,
):
    html = (FIXTURES / "pokemon_basic_A1_1.html").read_text(encoding="utf-8")
    url_1 = "https://pocket.limitlesstcg.com/cards/A1/1"
    url_2 = "https://pocket.limitlesstcg.com/cards/A1/2"
    source = InMemoryCardSource(
        sets=[{"set_id": "A1", "name": "Genetic Apex", "release_date": "30 Oct 24"}],
        card_urls={"A1": [url_1, url_2]},
        card_pages={url_1: html, url_2: KeyboardInterrupt()},
    )

    with pytest.raises(CollectionInterrupted) as excinfo:
        collect_card_catalog(
            CardCollectionOptions(resume=False, concurrency=2), source, tmp_path
        )

    assert excinfo.value.collected_count == 1
    assert not (tmp_path / "cards.json").exists()
    staged = json.loads(
        (tmp_path / "cards.fresh.checkpoint.json").read_text(encoding="utf-8")
    )
    assert [card["url"] for card in staged] == [url_1]
