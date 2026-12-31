"""High-level card catalog collection workflow."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import requests

from .bronze_cards import (
    BRONZE_CARDS_RELATIVE_PATH,
    BronzeCardValidationError,
    build_bronze_cards_frame,
    write_bronze_cards_parquet,
)
from .config import CARDS_INDEX_URL, REQUEST_DELAY
from .fetch import FetchError
from .models import CardSchema, CardValidationError, validate_card
from .parse import parse_card_page
from .results import CollectionFailure, CollectionResult
from .sets import parse_card_urls, parse_sets

Logger = Callable[[str], None]

CATALOG_FILENAME = "cards.json"
CHECKPOINT_FILENAME = "cards.checkpoint.json"
FRESH_PROGRESS_FILENAME = "cards.fresh.checkpoint.json"
FAILURE_FILENAME = "failed_urls.json"
TEMPORARY_SUFFIX = ".tmp"


class CollectionError(RuntimeError):
    """A collection cannot proceed because its persisted state is invalid."""


class CollectionInterrupted(KeyboardInterrupt):
    """The operator stopped collection; whatever was collected is persisted.

    This stays a ``KeyboardInterrupt`` so that an ``except Exception`` added
    around the workflow later cannot silently swallow an operator's Ctrl+C.
    """

    def __init__(
        self,
        collected_count: int,
        progress_path: Path | None = None,
        failure_count: int = 0,
        *,
        resumable: bool = False,
    ) -> None:
        location = (
            f"progress saved to {progress_path}"
            if progress_path is not None
            else "no progress to save"
        )
        super().__init__(
            f"collection interrupted after {collected_count} new card(s) and "
            f"{failure_count} failure(s); {location}"
        )
        self.collected_count = collected_count
        self.progress_path = progress_path
        self.failure_count = failure_count
        self.resumable = resumable


class CardSource(Protocol):
    def list_sets(self) -> list[dict[str, Any]]: ...

    def list_card_urls(self, set_id: str) -> list[str]: ...

    def get_card_page(self, url: str) -> str: ...


@dataclass(frozen=True, slots=True)
class CardCollectionOptions:
    test_mode: bool = False
    only_set: str | None = None
    resume: bool = True
    incremental: bool = False
    concurrency: int = 1
    save_every: int = 50
    allow_shrink: bool = False

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")


@dataclass(frozen=True, slots=True)
class CardCollectionSummary:
    cards: list[CardSchema]


@dataclass(slots=True)
class InMemoryCardSource:
    sets: list[dict[str, Any]]
    card_urls: dict[str, list[str]]
    card_pages: dict[str, str | BaseException]

    def list_sets(self) -> list[dict[str, Any]]:
        return self.sets

    def list_card_urls(self, set_id: str) -> list[str]:
        return self.card_urls[set_id]

    def get_card_page(self, url: str) -> str:
        page = self.card_pages[url]
        if isinstance(page, BaseException):
            raise page
        return page


class HttpCardSource:
    """Limitless card source with transport and rate limiting kept local."""

    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        delay: float = REQUEST_DELAY,
    ) -> None:
        self._owns_session = session is None
        self._external_session = session
        self._session_lock = threading.Lock()
        self._local = threading.local()
        self._created_sessions: list[requests.Session] = []
        if self._owns_session:
            main_session = requests.Session()
            self._local.session = main_session
            self._created_sessions.append(main_session)
        self._delay = delay

    def _get_session(self) -> requests.Session:
        if not self._owns_session:
            assert self._external_session is not None
            return self._external_session
        session: requests.Session | None = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
            with self._session_lock:
                self._created_sessions.append(session)
        return session

    def list_sets(self) -> list[dict[str, Any]]:
        from .fetch import fetch_html

        return parse_sets(fetch_html(CARDS_INDEX_URL, session=self._get_session()))

    def list_card_urls(self, set_id: str) -> list[str]:
        from .fetch import fetch_html

        html = fetch_html(f"{CARDS_INDEX_URL}/{set_id}", session=self._get_session())
        return parse_card_urls(html, set_id)

    def get_card_page(self, url: str) -> str:
        from .fetch import fetch_html

        html = fetch_html(url, session=self._get_session())
        if self._delay:
            time.sleep(self._delay)
        return html

    def close(self) -> None:
        if self._owns_session:
            with self._session_lock:
                sessions = list(self._created_sessions)
                self._created_sessions.clear()
            for session in sessions:
                session.close()

    def __enter__(self) -> HttpCardSource:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _write_json(path: Path, data: Any) -> None:
    """Replace ``path`` atomically, so an interrupt cannot truncate it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f"{path.name}{TEMPORARY_SUFFIX}")
    try:
        staging.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise


def _load_checkpoint(path: Path) -> dict[str, CardSchema]:
    if not path.exists():
        return {}
    try:
        cards = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cards, list):
            raise TypeError("checkpoint root must be a list")
        parsed_cards = [CardSchema.from_dict(card) for card in cards]
        return {card.url: card for card in parsed_cards}
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise CollectionError(f"malformed checkpoint {path}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class _CatalogPaths:
    """Where one collection run reads and writes its artifacts."""

    catalog: Path
    checkpoint: Path
    failures: Path
    staging: Path
    bronze_cards: Path

    @classmethod
    def under(cls, directory: Path) -> _CatalogPaths:
        return cls(
            catalog=directory / CATALOG_FILENAME,
            checkpoint=directory / CHECKPOINT_FILENAME,
            failures=directory / FAILURE_FILENAME,
            staging=directory / FRESH_PROGRESS_FILENAME,
            bronze_cards=directory / BRONZE_CARDS_RELATIVE_PATH,
        )


@dataclass(slots=True)
class _CollectionProgress:
    """Accumulated state of a single collection run.

    Deliberately mutable, unlike ``_CatalogPaths``: the gathering loop has to
    leave partial state behind that survives a ``KeyboardInterrupt``, and
    copying the card dictionary per card would make a 3900-card run quadratic.
    """

    collected: dict[str, CardSchema]
    failures: list[CollectionFailure] = field(default_factory=list)
    collected_count: int = 0
    skipped_count: int = 0
    processed_since_save: int = 0

    def as_artifact(self) -> list[dict[str, Any]]:
        return [card.to_dict() for card in self.collected.values()]

    def record(
        self,
        url: str,
        outcome: CardSchema | CollectionFailure,
        *,
        save_every: int,
        save: Callable[[], Path],
    ) -> None:
        if isinstance(outcome, CollectionFailure):
            self.failures.append(outcome)
            return
        self.collected[url] = outcome
        self.collected_count += 1
        self.processed_since_save += 1
        if self.processed_since_save >= save_every:
            save()
            self.processed_since_save = 0


def _select_sets(
    sets: list[dict[str, Any]], options: CardCollectionOptions
) -> list[dict[str, Any]]:
    if options.only_set:
        return [item for item in sets if item["set_id"] == options.only_set]
    if options.test_mode:
        return sets[:2]
    return sets


def _fetch_and_parse(
    source: CardSource, url: str
) -> tuple[str, CardSchema | CollectionFailure]:
    try:
        card = parse_card_page(source.get_card_page(url), url)
        validate_card(card)
    except (FetchError, CardValidationError) as exc:
        return url, CollectionFailure(url, str(exc))
    return url, card


def _gather_cards(
    options: CardCollectionOptions,
    source: CardSource,
    sets: list[dict[str, Any]],
    progress: _CollectionProgress,
    save: Callable[[], Path],
) -> None:
    executor: ThreadPoolExecutor | None = (
        ThreadPoolExecutor(max_workers=options.concurrency)
        if options.concurrency > 1
        else None
    )
    try:
        for set_info in sets:
            set_id = set_info["set_id"]
            try:
                urls = source.list_card_urls(set_id)
            except FetchError as exc:
                progress.failures.append(
                    CollectionFailure(f"{set_id} (set page)", str(exc))
                )
                continue

            pending_urls: list[str] = []
            for url in urls:
                if url in progress.collected:
                    progress.skipped_count += 1
                else:
                    pending_urls.append(url)

            if executor is None:
                for url in pending_urls:
                    _, outcome = _fetch_and_parse(source, url)
                    progress.record(
                        url, outcome, save_every=options.save_every, save=save
                    )
            else:
                chunk_size = max(options.concurrency, options.save_every)
                for start in range(0, len(pending_urls), chunk_size):
                    chunk = pending_urls[start : start + chunk_size]
                    futures = [
                        executor.submit(_fetch_and_parse, source, url) for url in chunk
                    ]
                    try:
                        for future in futures:
                            url, outcome = future.result()
                            progress.record(
                                url, outcome, save_every=options.save_every, save=save
                            )
                    except KeyboardInterrupt:
                        for future in futures:
                            future.cancel()
                        raise
    except KeyboardInterrupt:
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
            executor = None
        raise
    finally:
        if executor is not None:
            executor.shutdown(wait=True)


@dataclass(frozen=True, slots=True)
class _CatalogBaseline:
    total_count: int
    set_counts: dict[str, int]


def _count_by_set(records: list[Any]) -> dict[str, int]:
    set_counts: Counter[str] = Counter()
    for item in records:
        if isinstance(item, dict):
            set_id = item.get("set_id")
            if isinstance(set_id, str) and set_id:
                set_counts[set_id] += 1
    return dict(set_counts)


def _read_artifact_baseline(path: Path) -> _CatalogBaseline:
    """Measure card totals and per-set counts in a persisted artifact."""
    if not path.exists():
        return _CatalogBaseline(total_count=0, set_counts={})
    try:
        published = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CollectionError(
            f"cannot read {path} to size the existing catalog: {exc}. "
            "Repair it or move it aside before collecting."
        ) from exc
    if not isinstance(published, list):
        raise CollectionError(
            f"cannot read {path} to size the existing catalog: expected a list, "
            f"found {type(published).__name__}."
        )
    return _CatalogBaseline(
        total_count=len(published),
        set_counts=_count_by_set(published),
    )


def _catalog_baseline(paths: _CatalogPaths, log: Logger) -> _CatalogBaseline:
    """The total and per-set card counts a new catalog must not fall below.

    The published catalog is authoritative, so an unreadable one stops the run.
    The checkpoint is working state that a fresh rebuild is meant to replace, so
    an unreadable one only loses its vote - loudly, never silently.
    """
    catalog_base = _read_artifact_baseline(paths.catalog)
    try:
        checkpoint_base = _read_artifact_baseline(paths.checkpoint)
    except CollectionError as exc:
        log(f"warning: unreadable checkpoint ignored while sizing the catalog: {exc}")
        return catalog_base
    merged_sets = dict(catalog_base.set_counts)
    for set_id, count in checkpoint_base.set_counts.items():
        merged_sets[set_id] = max(merged_sets.get(set_id, 0), count)
    return _CatalogBaseline(
        total_count=max(catalog_base.total_count, checkpoint_base.total_count),
        set_counts=merged_sets,
    )


def _per_set_regressions(
    baseline_sets: dict[str, int],
    new_cards: list[dict[str, Any]],
) -> list[str]:
    new_set_counts = _count_by_set(new_cards)
    regressions: list[str] = []
    for set_id in sorted(baseline_sets):
        expected = baseline_sets[set_id]
        actual = new_set_counts.get(set_id, 0)
        if actual == 0:
            regressions.append(f"{set_id} (missing; had {expected})")
        elif actual < expected:
            regressions.append(f"{set_id} ({expected} -> {actual})")
    return regressions


def _refuse_publication(
    progress: _CollectionProgress,
    paths: _CatalogPaths,
    options: CardCollectionOptions,
    reason: str,
) -> CollectionError:
    """Keep the collected cards reachable, then explain how to proceed.

    In resume mode the landing spot is the canonical checkpoint: ``collected``
    started from it and only ever grew, so writing it back cannot shrink it, and
    a re-run then skips every card this run already fetched.
    """
    landing = paths.checkpoint if options.resume else paths.staging
    if progress.collected:
        _write_json(landing, progress.as_artifact())
    recovery = (
        f"The {progress.collected_count} collected card(s) are in {landing}, so "
        "a re-run resumes from there."
        if options.resume
        else f"The {progress.collected_count} collected card(s) are staged in "
        f"{landing} for inspection; a re-run collects them again."
    )
    return CollectionError(f"{reason} {recovery}")


def _publish_catalog(
    progress: _CollectionProgress,
    paths: _CatalogPaths,
    options: CardCollectionOptions,
    sets: list[dict[str, Any]],
    log: Logger,
) -> CollectionResult[CardCollectionSummary]:
    artifact_cards = progress.as_artifact()
    # An empty catalog is never a legitimate result, so --allow-shrink cannot
    # license one: every fetch failing looks identical to the site disappearing.
    if not artifact_cards:
        raise _refuse_publication(
            progress,
            paths,
            options,
            f"refusing to publish an empty catalog to {paths.catalog} after "
            f"{len(progress.failures)} failure(s).",
        )

    # A scoped re-scrape (--set/--test), or a run that lost cards to failures,
    # would otherwise publish a fraction of the catalog over the whole of it.
    baseline = _catalog_baseline(paths, log)
    if not options.allow_shrink:
        regressions = _per_set_regressions(baseline.set_counts, artifact_cards)
        if regressions:
            raise _refuse_publication(
                progress,
                paths,
                options,
                f"refusing to shrink established sets in {paths.catalog}: "
                f"{', '.join(regressions)}. Re-run with --allow-shrink to "
                "publish anyway, or collect all sets before publishing.",
            )
        if len(artifact_cards) < baseline.total_count:
            raise _refuse_publication(
                progress,
                paths,
                options,
                f"refusing to shrink {paths.catalog} from {baseline.total_count} to "
                f"{len(artifact_cards)} card(s). Re-run with --allow-shrink to "
                "publish anyway, or without --set/--test to collect the full catalog.",
            )

    cards = list(progress.collected.values())
    try:
        bronze_frame = build_bronze_cards_frame(cards, sets)
        write_bronze_cards_parquet(bronze_frame, paths.bronze_cards)
    except BronzeCardValidationError as exc:
        raise CollectionError(
            f"refusing to publish invalid Bronze Card Print data to "
            f"{paths.bronze_cards}: {exc}"
        ) from exc

    _write_json(paths.checkpoint, artifact_cards)
    _write_json(paths.catalog, artifact_cards)
    _write_json(paths.failures, [failure.item_id for failure in progress.failures])
    paths.staging.unlink(missing_ok=True)
    log(
        f"done: {len(artifact_cards)} cards, {len(progress.failures)} failure(s) "
        f"-> {paths.catalog} & {paths.bronze_cards}"
    )
    return CollectionResult(
        collected_count=progress.collected_count,
        skipped_count=progress.skipped_count,
        failures=progress.failures,
        artifacts={
            "catalog": paths.catalog,
            "checkpoint": paths.checkpoint,
            "failures": paths.failures,
            "bronze_cards": paths.bronze_cards,
        },
        summary=CardCollectionSummary(cards=cards),
    )


def _load_initial_collected(
    paths: _CatalogPaths, options: CardCollectionOptions
) -> dict[str, CardSchema]:
    if options.incremental:
        collected = _load_checkpoint(paths.catalog)
        if options.resume:
            for url, card in _load_checkpoint(paths.checkpoint).items():
                collected.setdefault(url, card)
        return collected
    return _load_checkpoint(paths.checkpoint) if options.resume else {}


def collect_card_catalog(
    options: CardCollectionOptions,
    source: CardSource,
    output_directory: Path,
    *,
    log: Logger = print,
) -> CollectionResult[CardCollectionSummary]:
    paths = _CatalogPaths.under(output_directory)
    # A fresh run stages progress beside the canonical checkpoint instead of
    # inside it, so an interrupted re-scrape can never replace a complete
    # catalog with the handful of cards it managed to fetch.
    progress_path = paths.checkpoint if options.resume else paths.staging
    progress = _CollectionProgress(
        collected=_load_initial_collected(paths, options)
    )

    def save_progress() -> Path:
        _write_json(progress_path, progress.as_artifact())
        return progress_path

    all_sets: list[dict[str, Any]] = []
    try:
        all_sets = source.list_sets()
        _gather_cards(
            options,
            source,
            _select_sets(all_sets, options),
            progress,
            save_progress,
        )
    except KeyboardInterrupt:
        staged = save_progress() if progress.collected else None
        log(
            f"interrupted: {progress.collected_count} new card(s), "
            f"{len(progress.failures)} failure(s); "
            f"{'staged in ' + str(staged) if staged else 'nothing written'}; "
            f"{paths.catalog} left untouched"
        )
        # The operator chose to stop, so the original traceback adds nothing.
        raise CollectionInterrupted(
            progress.collected_count,
            staged,
            len(progress.failures),
            resumable=options.resume,
        ) from None

    return _publish_catalog(progress, paths, options, all_sets, log)
