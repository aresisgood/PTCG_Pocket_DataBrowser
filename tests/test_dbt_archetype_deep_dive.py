"""Seam tests for dbt mart_archetype_consensus and mart_card_lift."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from tests.dbt_helpers import build_synthetic_deep_dive_gold_duckdb


@pytest.fixture(scope="module")
def deep_dive_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_deep_dive_gold_duckdb(tmp_path_factory.mktemp("dbt_deep_dive"))


def test_mart_archetype_consensus_aggregates_all_eligible_decklists_and_merges_alt_arts(
    deep_dive_gold_duckdb: Path,
) -> None:
    with duckdb.connect(str(deep_dive_gold_duckdb), read_only=True) as con:
        rows = con.execute(
            """
            SELECT
                format_era_id,
                archetype_id,
                card_name,
                archetype_entries,
                entries_with_card,
                adoption_rate,
                avg_copies_when_included,
                avg_copies_overall,
                card_role
            FROM mart_archetype_consensus
            ORDER BY format_era_id, archetype_id, adoption_rate DESC, card_name ASC
            """
        ).fetchall()

    # Unclassified, CUSTOM, Small, no-decklist, and multi-deck entries must all be excluded.
    assert all(row[1] != "unclassified" for row in rows)

    by_key = {(row[0], row[1], row[2]): row for row in rows}

    # Format Era A1 is isolated from Era B1 (Sabrina 100% in A1 vs 4/6 in B1)
    assert by_key[("A1", "pikachu-ex", "Sabrina")][3:9] == (1, 1, 1.0, 2.0, 2.0, "core")

    # Format Era B1 pikachu-ex: 6 valid single-deck eligible entries (p1..p6)
    # Alt-art A1-96 + A1-259 collapse into a single Card row with adoption=1.0, avg_copies=2.0
    pika = by_key[("B1", "pikachu-ex", "Pikachu ex")]
    assert pika[3] == 6
    assert pika[4] == 6
    assert pika[5] == pytest.approx(1.0)
    assert pika[6] == pytest.approx(2.0)
    assert pika[7] == pytest.approx(2.0)
    assert pika[8] == "core"

    # Sabrina: 4 of 6 entries (2+1+1+1 = 5 copies) -> adoption=4/6, avg_included=1.25, avg_all=5/6
    sabrina = by_key[("B1", "pikachu-ex", "Sabrina")]
    assert sabrina[3] == 6
    assert sabrina[4] == 4
    assert sabrina[5] == pytest.approx(4 / 6)
    assert sabrina[6] == pytest.approx(1.25)
    assert sabrina[7] == pytest.approx(5 / 6)
    assert sabrina[8] == "flex"

    # Zapdos ex: 3 of 6 entries, 2 copies each -> adoption=0.5, avg_included=2.0, avg_all=1.0
    zapdos = by_key[("B1", "pikachu-ex", "Zapdos ex")]
    assert zapdos[3] == 6
    assert zapdos[4] == 3
    assert zapdos[5] == pytest.approx(0.5)
    assert zapdos[6] == pytest.approx(2.0)
    assert zapdos[7] == pytest.approx(1.0)
    assert zapdos[8] == "flex"

    # Red Card: only p4 (not p_multi, not c1, not s1) -> 1 of 6 entries, tech role
    red_card = by_key[("B1", "pikachu-ex", "Red Card")]
    assert red_card[3] == 6
    assert red_card[4] == 1
    assert red_card[5] == pytest.approx(1 / 6)
    assert red_card[6] == pytest.approx(1.0)
    assert red_card[7] == pytest.approx(1 / 6)
    assert red_card[8] == "tech"


def test_mart_card_lift_computes_non_mirror_win_rate_top_cut_lift_and_guards_small_samples(
    deep_dive_gold_duckdb: Path,
) -> None:
    with duckdb.connect(str(deep_dive_gold_duckdb), read_only=True) as con:
        rows = con.execute(
            """
            SELECT
                format_era_id,
                archetype_id,
                card_name,
                with_entries,
                without_entries,
                with_non_mirror_wins,
                with_non_mirror_losses,
                with_non_mirror_decisive_matches,
                without_non_mirror_wins,
                without_non_mirror_losses,
                without_non_mirror_decisive_matches,
                with_non_mirror_win_rate,
                without_non_mirror_win_rate,
                win_rate_lift,
                win_rate_lift_ci_lower,
                win_rate_lift_ci_upper,
                eb_win_rate_lift,
                is_win_rate_lift_significant,
                with_top_cut_field_entries,
                with_top_cut_entries,
                without_top_cut_field_entries,
                without_top_cut_entries,
                with_top_cut_rate,
                without_top_cut_rate,
                top_cut_rate_lift,
                top_cut_lift_ci_lower,
                top_cut_lift_ci_upper,
                is_top_cut_lift_significant
            FROM mart_card_lift
            ORDER BY format_era_id, archetype_id, card_name
            """
        ).fetchall()

    by_key = {(row[0], row[1], row[2]): row for row in rows}

    # 100%-adopted core card Pikachu ex has no without-group -> excluded from mart_card_lift
    assert ("B1", "pikachu-ex", "Pikachu ex") not in by_key

    # 1. Zapdos ex: large sample, strong positive Non-Mirror Win Rate lift & Top Cut lift
    # With: 3 entries, 24W-6L (80.0%), Top Cut 3/3 (100%)
    # Without: 3 entries, 9W-23L (28.125%), Top Cut 0/3 (0%)
    zap = by_key[("B1", "pikachu-ex", "Zapdos ex")]
    assert zap[3:5] == (3, 3)
    assert zap[5:8] == (24, 6, 30)
    assert zap[8:11] == (9, 23, 32)
    assert zap[11] == pytest.approx(24 / 30)
    assert zap[12] == pytest.approx(9 / 32)
    assert zap[13] == pytest.approx((24 / 30) - (9 / 32))
    assert zap[14] > 0.0
    assert zap[14] < zap[13] < zap[15] <= 1.0
    assert 0.0 < zap[16] < zap[13]  # Empirical Bayes shrinks slightly toward 0
    assert zap[17] is True  # Statistically significant positive win-rate lift
    assert zap[18:22] == (3, 3, 3, 0)
    assert zap[22] == pytest.approx(1.0)
    assert zap[23] == pytest.approx(0.0)
    assert zap[24] == pytest.approx(1.0)
    assert zap[25] > 0.0
    assert zap[27] is True  # Statistically significant Top Cut lift

    # 2. Red Card: tiny sample (1 entry, 2W-0L = 100% Non-Mirror Win Rate) must NOT be significant
    # With: 1 entry, 2W-0L (100%); Without: 5 entries, 31W-29L (51.67%)
    red = by_key[("B1", "pikachu-ex", "Red Card")]
    assert red[3:5] == (1, 5)
    assert red[5:8] == (2, 0, 2)
    assert red[8:11] == (31, 29, 60)
    assert red[11] == pytest.approx(1.0)
    assert red[12] == pytest.approx(31 / 60)
    assert red[13] == pytest.approx(1.0 - (31 / 60))
    assert red[14] < 0.0 < red[15]  # Newcombe-Wilson 95% CI crosses 0
    assert red[17] is False  # Small sample noise is NOT significant
    assert abs(red[16]) < abs(red[13]) * 0.25  # Empirical Bayes strongly shrinks n=2 noise

    # 3. Darkrai ex in B1: spans Major (with Top Cut) + Swiss-only (no Top Cut)
    # top_cut_field_entries must count ONLY Major entries (1 with Sabrina, 1 without), not Swiss
    darkrai_sab = by_key[("B1", "darkrai-ex", "Sabrina")]
    assert darkrai_sab[3:5] == (2, 2)  # 2 total entries each across Major + Swiss
    assert darkrai_sab[18:22] == (1, 1, 1, 0)  # only Major counts toward Top Cut denominator
    assert darkrai_sab[22] == pytest.approx(1.0)
    assert darkrai_sab[23] == pytest.approx(0.0)
    assert darkrai_sab[27] is False  # n=1 vs n=1 Top Cut is NOT significant
