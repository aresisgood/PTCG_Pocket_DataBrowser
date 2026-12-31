"""Seam tests for AnalysisEngine Gold DuckDB Meta Overview and Weekly Trends queries."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from analysis import AnalysisEngine, MetaQuery
from tests.dbt_helpers import build_synthetic_meta_gold_duckdb


@pytest.fixture(scope="module")
def meta_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_meta_gold_duckdb(tmp_path_factory.mktemp("meta_overview_gold"))


def test_meta_filter_options_lists_eras_and_selects_latest_era_with_data(
    meta_gold_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(meta_gold_duckdb)

    options = engine.meta_filter_options()

    assert [(e.format_era_id, e.eligible_tournaments) for e in options.eras] == [
        ("A1", 1),
        ("B1", 3),
        ("C1", 0),
    ]
    assert options.default_format_era_id == "B1"
    assert options.latest_tournament_date == date(2026, 10, 30)
    assert options.tiers == ("all", "Standard", "Major")
    assert options.windows == (None, 7, 14, 30)
    assert options.phases == ("all", "swiss", "top_cut")


def test_meta_overview_slices_by_era_tier_rolling_window_and_phase(
    meta_gold_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(meta_gold_duckdb)

    # 1. Full Era B1 (all eligible tiers >=50, all phases)
    full_b1 = engine.meta_overview(MetaQuery(format_era_id="B1"))
    assert full_b1.eligible_tournaments == 3
    assert full_b1.total_entries == 10
    assert full_b1.total_matches == 8  # 1 + 3 + 4 valid matches (bye/custom/small excluded)
    assert full_b1.date_start == date(2026, 10, 5)
    assert full_b1.date_end == date(2026, 10, 30)
    assert {a.archetype_id for a in full_b1.archetypes} == {
        "darkrai-ex",
        "pikachu-ex",
        "mewtwo-ex",
    }
    by_id = {a.archetype_id: a for a in full_b1.archetypes}
    # pikachu-ex in B1: 4 entries (4/10=0.4); top_cut_entries=2 out of 3 in Top Cut events -> 2/3
    # (Swiss-only w1 tournament does not dilute top_cut_rate);
    # non-mirror wins=3, non-mirror losses=2 -> 3/5=0.6; draws=1 / 8 total_matches -> 0.125
    assert by_id["pikachu-ex"].entries == 4
    assert by_id["pikachu-ex"].meta_share == pytest.approx(0.4)
    assert by_id["pikachu-ex"].top_cut_entries == 2
    assert by_id["pikachu-ex"].top_cut_rate == pytest.approx(2 / 3)
    assert by_id["pikachu-ex"].non_mirror_wins == 3
    assert by_id["pikachu-ex"].non_mirror_losses == 2
    assert by_id["pikachu-ex"].non_mirror_win_rate == pytest.approx(0.6)
    assert by_id["pikachu-ex"].draws == 1
    assert by_id["pikachu-ex"].total_matches == 8
    assert by_id["pikachu-ex"].draw_rate == pytest.approx(1 / 8)

    # 2. Tier filter: Major only (t_b1_w3_major)
    major_b1 = engine.meta_overview(MetaQuery(format_era_id="B1", tournament_tier="Major"))
    assert major_b1.eligible_tournaments == 1
    assert major_b1.total_entries == 4
    assert major_b1.total_matches == 3
    major_by_id = {a.archetype_id: a for a in major_b1.archetypes}
    assert major_by_id["darkrai-ex"].entries == 2
    assert major_by_id["darkrai-ex"].meta_share == pytest.approx(0.5)
    assert major_by_id["darkrai-ex"].non_mirror_win_rate == pytest.approx(1.0)

    # 3. Rolling window filter: 7d (only 2026-10-30), 14d (10-19 + 10-30), 30d (all 3)
    w7 = engine.meta_overview(MetaQuery(format_era_id="B1", window_days=7))
    assert w7.eligible_tournaments == 1
    assert w7.date_start == date(2026, 10, 30)
    assert w7.date_end == date(2026, 10, 30)

    w14 = engine.meta_overview(MetaQuery(format_era_id="B1", window_days=14))
    assert w14.eligible_tournaments == 2
    assert w14.date_start == date(2026, 10, 19)

    w30 = engine.meta_overview(MetaQuery(format_era_id="B1", window_days=30))
    assert w30.eligible_tournaments == 3

    # Major + 7d -> no Major in last 7 days -> clean empty slice
    major_7d = engine.meta_overview(
        MetaQuery(format_era_id="B1", tournament_tier="Major", window_days=7)
    )
    assert major_7d.eligible_tournaments == 0
    assert major_7d.total_entries == 0
    assert major_7d.archetypes == ()

    # 4. Phase filter: Swiss vs Top Cut
    swiss_b1 = engine.meta_overview(MetaQuery(format_era_id="B1", phase="swiss"))
    assert swiss_b1.total_matches == 6  # 1 (w1) + 2 (major swiss) + 3 (w4 swiss)
    swiss_pika = {a.archetype_id: a for a in swiss_b1.archetypes}["pikachu-ex"]
    assert swiss_pika.non_mirror_win_rate == pytest.approx(2 / 3)
    assert swiss_pika.draw_rate == pytest.approx(1 / 6)

    top_cut_b1 = engine.meta_overview(MetaQuery(format_era_id="B1", phase="top_cut"))
    assert top_cut_b1.eligible_tournaments == 2  # major + w4_std have Top Cut
    assert top_cut_b1.total_entries == 4  # m_p1, m_p3, w4_p1, w4_p4
    assert top_cut_b1.total_matches == 2
    tc_by_id = {a.archetype_id: a for a in top_cut_b1.archetypes}
    assert tc_by_id["pikachu-ex"].entries == 2
    assert tc_by_id["pikachu-ex"].meta_share == pytest.approx(0.5)
    assert tc_by_id["pikachu-ex"].top_cut_rate == pytest.approx(2 / 3)
    assert tc_by_id["pikachu-ex"].non_mirror_win_rate == pytest.approx(0.5)


def test_meta_trends_computes_weekly_share_win_rate_and_handles_empty_era(
    meta_gold_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(meta_gold_duckdb)

    trends = engine.meta_trends(MetaQuery(format_era_id="B1"))
    assert trends.weeks == (date(2026, 10, 5), date(2026, 10, 19), date(2026, 10, 26))
    assert set(trends.archetype_ids) == {"pikachu-ex", "darkrai-ex", "mewtwo-ex"}

    by_week_arch = {(p.tournament_week, p.archetype_id): p for p in trends.points}
    pika_w1 = by_week_arch[(date(2026, 10, 5), "pikachu-ex")]
    assert pika_w1.meta_share == pytest.approx(0.5)
    assert pika_w1.non_mirror_win_rate == pytest.approx(1.0)
    assert pika_w1.draw_rate == pytest.approx(0.0)

    pika_w4 = by_week_arch[(date(2026, 10, 26), "pikachu-ex")]
    assert pika_w4.meta_share == pytest.approx(0.5)
    assert pika_w4.non_mirror_win_rate == pytest.approx(1.0)
    assert pika_w4.draw_rate == pytest.approx(0.2)

    only_darkrai = engine.meta_trends(
        MetaQuery(format_era_id="B1"),
        archetype_ids=["darkrai-ex"],
    )
    assert only_darkrai.archetype_ids == ("darkrai-ex",)
    assert {p.archetype_id for p in only_darkrai.points} == {"darkrai-ex"}

    empty_overview = engine.meta_overview(MetaQuery(format_era_id="C1"))
    assert empty_overview.eligible_tournaments == 0
    assert empty_overview.archetypes == ()

    empty_trends = engine.meta_trends(MetaQuery(format_era_id="C1"))
    assert empty_trends.weeks == ()
    assert empty_trends.points == ()


def test_meta_query_validates_parameters() -> None:
    with pytest.raises(ValueError):
        MetaQuery(tournament_tier="Small")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MetaQuery(window_days=10)
    with pytest.raises(ValueError):
        MetaQuery(phase="finals")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        MetaQuery(min_entries=0)
    with pytest.raises(ValueError):
        MetaQuery(top_n_trends=0)
