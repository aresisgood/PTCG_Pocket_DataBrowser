"""Seam tests for AnalysisEngine Gold DuckDB Archetype Deep-Dive queries."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from analysis import AnalysisArtifactError, AnalysisEngine, ArchetypeDetailQuery
from tests.dbt_helpers import build_synthetic_deep_dive_gold_duckdb


@pytest.fixture(scope="module")
def deep_dive_engine_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_deep_dive_gold_duckdb(tmp_path_factory.mktemp("deep_dive_engine"))


def test_archetype_deep_dive_options_lists_eras_and_archetypes_per_era(
    deep_dive_engine_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(deep_dive_engine_duckdb)

    default_opts = engine.archetype_deep_dive_options()
    assert [era.format_era_id for era in default_opts.eras] == ["A1", "B1", "C1"]
    assert default_opts.default_format_era_id == "B1"
    assert [(a.archetype_id, a.decklist_entries) for a in default_opts.archetypes] == [
        ("pikachu-ex", 6),
        ("darkrai-ex", 4),
    ]

    a1_opts = engine.archetype_deep_dive_options(format_era_id="A1")
    assert [(a.archetype_id, a.decklist_entries) for a in a1_opts.archetypes] == [
        ("darkrai-ex", 1),
        ("pikachu-ex", 1),
    ]

    empty_opts = engine.archetype_deep_dive_options(format_era_id="C1")
    assert empty_opts.archetypes == ()


def test_archetype_detail_returns_consensus_decklist_and_filtered_card_lifts(
    deep_dive_engine_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(deep_dive_engine_duckdb)

    detail = engine.archetype_detail(
        ArchetypeDetailQuery(archetype_id="pikachu-ex", format_era_id="B1")
    )
    assert detail is not None
    assert detail.format_era_id == "B1"
    assert detail.era_name == "Shining Horizon"
    assert detail.archetype_id == "pikachu-ex"
    assert detail.archetype_name == "Pikachu ex"
    assert detail.decklist_entries == 6
    assert detail.non_mirror_wins == 33
    assert detail.non_mirror_losses == 29
    assert detail.non_mirror_win_rate == pytest.approx(33 / 62)

    assert [(c.card_name, c.card_role) for c in detail.consensus_cards] == [
        ("Pikachu ex", "core"),
        ("Sabrina", "flex"),
        ("Zapdos ex", "flex"),
        ("Red Card", "tech"),
    ]
    by_card = {c.card_name: c for c in detail.consensus_cards}
    assert by_card["Pikachu ex"].adoption_rate == pytest.approx(1.0)
    assert by_card["Pikachu ex"].avg_copies_when_included == pytest.approx(2.0)
    assert by_card["Sabrina"].adoption_rate == pytest.approx(4 / 6)
    assert by_card["Sabrina"].avg_copies_when_included == pytest.approx(1.25)

    lifts_by_card = {row.card_name: row for row in detail.card_lifts}
    assert set(lifts_by_card.keys()) == {"Zapdos ex", "Sabrina", "Red Card"}
    assert detail.excluded_low_sample_lifts == 0

    zap = lifts_by_card["Zapdos ex"]
    assert zap.with_entries == 3
    assert zap.without_entries == 3
    assert zap.with_non_mirror_decisive_matches == 30
    assert zap.without_non_mirror_decisive_matches == 32
    assert zap.is_win_rate_lift_significant is True
    assert zap.is_top_cut_lift_significant is True

    red = lifts_by_card["Red Card"]
    assert red.with_entries == 1
    assert red.without_entries == 5
    assert red.with_non_mirror_decisive_matches == 2
    assert red.without_non_mirror_decisive_matches == 60
    assert red.is_win_rate_lift_significant is False

    # Tighter sample threshold hides Red Card (n=1, 2 matches) while keeping Zapdos ex & Sabrina
    filtered = engine.archetype_detail(
        ArchetypeDetailQuery(
            archetype_id="pikachu-ex",
            format_era_id="B1",
            min_group_entries=2,
            min_group_matches=5,
        )
    )
    assert filtered is not None
    assert {row.card_name for row in filtered.card_lifts} == {"Zapdos ex", "Sabrina"}
    assert filtered.excluded_low_sample_lifts == 1

    # Unknown archetype returns None
    assert (
        engine.archetype_detail(
            ArchetypeDetailQuery(archetype_id="nonexistent-deck", format_era_id="B1")
        )
        is None
    )


def test_archetype_detail_query_validates_parameters() -> None:
    with pytest.raises(ValueError):
        ArchetypeDetailQuery(archetype_id="   ")
    with pytest.raises(ValueError):
        ArchetypeDetailQuery(archetype_id="pikachu-ex", min_group_entries=0)
    with pytest.raises(ValueError):
        ArchetypeDetailQuery(archetype_id="pikachu-ex", min_group_matches=-1)


def test_archetype_deep_dive_raises_artifact_error_when_required_marts_missing(
    tmp_path: Path,
) -> None:
    card_only_db = tmp_path / "card_only.duckdb"
    with duckdb.connect(str(card_only_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")

    engine = AnalysisEngine.from_duckdb(card_only_db)
    with pytest.raises(AnalysisArtifactError):
        engine.archetype_deep_dive_options()
    with pytest.raises(AnalysisArtifactError):
        engine.archetype_detail(ArchetypeDetailQuery(archetype_id="pikachu-ex"))
