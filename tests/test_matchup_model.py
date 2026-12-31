"""TDD seam tests for deck matchup features, symmetric LightGBM, SHAP, and model artifacts."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import joblib
import pytest

from analysis.matchup_features import (
    CatalogCardMeta,
    build_pair_feature_names,
    build_pair_feature_vector,
    extract_deck_features,
    select_core_cards,
)
from analysis.matchup_model import (
    MATCHUP_MODEL_ARTIFACT_VERSION,
    MatchupRecord,
    SymmetricLightGBMModel,
    evaluate_time_split_benchmark,
    time_based_split,
    train_and_save_from_duckdb,
    train_symmetric_lightgbm,
)
from analysis.model_types import ModelArtifactError
from tests.dbt_helpers import build_synthetic_diagnosis_gold_duckdb


def _make_rps_catalog() -> dict[str, CatalogCardMeta]:
    """Synthetic catalog with Fire > Grass > Water > Fire weakness cycle plus trainers."""
    return {
        "card_fire_basic": CatalogCardMeta(
            card_id="card_fire_basic",
            card_name="Charmander",
            card_type="pokemon",
            trainer_type="",
            element="Fire",
            stage="Basic",
            evolves_from="",
            hp=60,
            weakness="Water",
            retreat_cost=1,
            ability_name="",
            attacks_json=json.dumps([{"cost": ["R"], "name": "Ember", "damage": "30"}]),
            is_ex=False,
        ),
        "card_fire_ex": CatalogCardMeta(
            card_id="card_fire_ex",
            card_name="Charizard ex",
            card_type="pokemon",
            trainer_type="",
            element="Fire",
            stage="Stage 2",
            evolves_from="Charmander",
            hp=180,
            weakness="Water",
            retreat_cost=2,
            ability_name="Blaze",
            attacks_json=json.dumps(
                [
                    {"cost": ["R", "C", "C"], "name": "Slash", "damage": "60"},
                    {"cost": ["R", "R", "C", "C"], "name": "Crimson Storm", "damage": "200"},
                ]
            ),
            is_ex=True,
        ),
        "card_grass_basic": CatalogCardMeta(
            card_id="card_grass_basic",
            card_name="Bulbasaur",
            card_type="pokemon",
            trainer_type="",
            element="Grass",
            stage="Basic",
            evolves_from="",
            hp=70,
            weakness="Fire",
            retreat_cost=1,
            ability_name="",
            attacks_json=json.dumps([{"cost": ["G"], "name": "Vine Whip", "damage": "30"}]),
            is_ex=False,
        ),
        "card_grass_ex": CatalogCardMeta(
            card_id="card_grass_ex",
            card_name="Venusaur ex",
            card_type="pokemon",
            trainer_type="",
            element="Grass",
            stage="Stage 2",
            evolves_from="Bulbasaur",
            hp=190,
            weakness="Fire",
            retreat_cost=3,
            ability_name="",
            attacks_json=json.dumps(
                [
                    {"cost": ["G", "C", "C"], "name": "Razor Leaf", "damage": "60"},
                    {"cost": ["G", "G", "C", "C"], "name": "Giant Bloom", "damage": "100+"},
                ]
            ),
            is_ex=True,
        ),
        "card_water_basic": CatalogCardMeta(
            card_id="card_water_basic",
            card_name="Staryu",
            card_type="pokemon",
            trainer_type="",
            element="Water",
            stage="Basic",
            evolves_from="",
            hp=50,
            weakness="Grass",
            retreat_cost=0,
            ability_name="",
            attacks_json=json.dumps([{"cost": ["W"], "name": "Smack", "damage": "20"}]),
            is_ex=False,
        ),
        "card_water_ex": CatalogCardMeta(
            card_id="card_water_ex",
            card_name="Starmie ex",
            card_type="pokemon",
            trainer_type="",
            element="Water",
            stage="Stage 1",
            evolves_from="Staryu",
            hp=130,
            weakness="Grass",
            retreat_cost=0,
            ability_name="",
            attacks_json=json.dumps([{"cost": ["W", "W"], "name": "Hydro Splash", "damage": "90"}]),
            is_ex=True,
        ),
        "card_research": CatalogCardMeta(
            card_id="card_research",
            card_name="Professor's Research",
            card_type="trainer",
            trainer_type="Supporter",
            element="",
            stage="",
            evolves_from="",
            hp=None,
            weakness="",
            retreat_cost=None,
            ability_name="",
            attacks_json="[]",
            is_ex=False,
        ),
        "card_pokeball": CatalogCardMeta(
            card_id="card_pokeball",
            card_name="Poke Ball",
            card_type="trainer",
            trainer_type="Item",
            element="",
            stage="",
            evolves_from="",
            hp=None,
            weakness="",
            retreat_cost=None,
            ability_name="",
            attacks_json="[]",
            is_ex=False,
        ),
        "card_cape": CatalogCardMeta(
            card_id="card_cape",
            card_name="Giant Cape",
            card_type="trainer",
            trainer_type="Tool",
            element="",
            stage="",
            evolves_from="",
            hp=None,
            weakness="",
            retreat_cost=None,
            ability_name="",
            attacks_json="[]",
            is_ex=False,
        ),
    }


def _make_rps_decks() -> dict[str, dict[str, float]]:
    base_trainers = {
        "card_research": 2.0,
        "card_pokeball": 2.0,
        "card_cape": 2.0,
    }
    return {
        "fire_deck": {"card_fire_basic": 2.0, "card_fire_ex": 2.0, **base_trainers},
        "grass_deck": {"card_grass_basic": 2.0, "card_grass_ex": 2.0, **base_trainers},
        "water_deck": {"card_water_basic": 2.0, "card_water_ex": 2.0, **base_trainers},
    }


def _make_rps_matches(repeats: int = 30) -> list[MatchupRecord]:
    """Build non-transitive rock-paper-scissors matches: Fire > Grass > Water > Fire."""
    matches: list[MatchupRecord] = []
    idx = 0
    cycle = [
        ("fire_deck", "fire", "grass_deck", "grass"),
        ("grass_deck", "grass", "water_deck", "water"),
        ("water_deck", "water", "fire_deck", "fire"),
    ]
    for _ in range(repeats):
        for winner_entry, winner_arch, loser_entry, loser_arch in cycle:
            idx += 1
            matches.append(
                MatchupRecord(
                    match_id=f"m_{idx}",
                    tournament_id=f"t_{(idx % 3) + 1}",
                    tournament_date=date(2026, 10, (idx % 3) + 1),
                    entry_a_id=winner_entry,
                    entry_b_id=loser_entry,
                    archetype_a_id=winner_arch,
                    archetype_b_id=loser_arch,
                    a_won=True,
                )
            )
    return matches


def test_feature_extraction_covers_curves_trainers_evolution_and_weakness_interactions() -> None:
    catalog = _make_rps_catalog()
    decks = _make_rps_decks()
    selected = select_core_cards(decks, catalog, max_pokemon_cards=4, max_trainer_cards=3)
    assert "card_research" in selected
    assert "card_fire_ex" in selected

    fire_feat = extract_deck_features(decks["fire_deck"], catalog, selected)
    grass_feat = extract_deck_features(decks["grass_deck"], catalog, selected)

    # Element, EX, evolution chain, trainer subtypes, HP/retreat/energy/damage curves
    assert fire_feat["ele_Fire"] == pytest.approx(4.0)
    assert fire_feat["weak_Water"] == pytest.approx(4.0)
    assert fire_feat["ex_weak_Water"] == pytest.approx(2.0)
    assert fire_feat["n_ex"] == pytest.approx(2.0)
    assert fire_feat["n_basic"] == pytest.approx(2.0)
    assert fire_feat["n_stage2"] == pytest.approx(2.0)
    assert fire_feat["evolution_chain_support_ratio"] == pytest.approx(1.0)
    assert fire_feat["n_supporter"] == pytest.approx(2.0)
    assert fire_feat["n_item"] == pytest.approx(2.0)
    assert fire_feat["n_tool"] == pytest.approx(2.0)
    assert fire_feat["hp_avg"] == pytest.approx(120.0)
    assert fire_feat["hp_max"] == pytest.approx(180.0)
    assert fire_feat["retreat_avg"] == pytest.approx(1.5)
    assert fire_feat["damage_peak"] == pytest.approx(200.0)
    assert grass_feat["variable_damage_ratio"] == pytest.approx(0.5)

    # Pairwise weakness interaction: Fire hits Grass's Fire weakness (1.0), Grass does NOT hit Water
    names = build_pair_feature_names(selected)
    vec_fg = build_pair_feature_vector(fire_feat, grass_feat, selected)
    vec_gf = build_pair_feature_vector(grass_feat, fire_feat, selected)
    fg_map = dict(zip(names, vec_fg, strict=True))
    gf_map = dict(zip(names, vec_gf, strict=True))

    assert fg_map["interaction_a_hits_b_weakness"] == pytest.approx(1.0)
    assert fg_map["interaction_b_hits_a_weakness"] == pytest.approx(0.0)
    assert fg_map["interaction_weakness_net_advantage"] == pytest.approx(1.0)
    assert fg_map["interaction_a_hits_b_ex_weakness"] == pytest.approx(1.0)
    assert fg_map["interaction_ex_weakness_net_advantage"] == pytest.approx(1.0)

    # Swapping decks negates net advantage
    assert gf_map["interaction_a_hits_b_weakness"] == pytest.approx(0.0)
    assert gf_map["interaction_b_hits_a_weakness"] == pytest.approx(1.0)
    assert gf_map["interaction_weakness_net_advantage"] == pytest.approx(-1.0)


def test_symmetric_lightgbm_learns_non_transitive_rock_paper_scissors_and_is_antisymmetric() -> (
    None
):
    catalog = _make_rps_catalog()
    decks = _make_rps_decks()
    matches = _make_rps_matches(repeats=35)

    model = train_symmetric_lightgbm(
        matches,
        decks,
        catalog,
        random_state=42,
    )

    p_fg = model.win_prob(decks["fire_deck"], decks["grass_deck"], catalog)
    p_gf = model.win_prob(decks["grass_deck"], decks["fire_deck"], catalog)
    p_gw = model.win_prob(decks["grass_deck"], decks["water_deck"], catalog)
    p_wg = model.win_prob(decks["water_deck"], decks["grass_deck"], catalog)
    p_wf = model.win_prob(decks["water_deck"], decks["fire_deck"], catalog)
    p_fw = model.win_prob(decks["fire_deck"], decks["water_deck"], catalog)
    p_ff = model.win_prob(decks["fire_deck"], decks["fire_deck"], catalog)

    # Non-transitive cycle: Fire > Grass > Water > Fire
    assert p_fg > 0.70
    assert p_gw > 0.70
    assert p_wf > 0.70

    # Strict antisymmetry: P(A, B) + P(B, A) == 1.0 and P(A, A) == 0.5
    assert p_fg + p_gf == pytest.approx(1.0, abs=1e-12)
    assert p_gw + p_wg == pytest.approx(1.0, abs=1e-12)
    assert p_wf + p_fw == pytest.approx(1.0, abs=1e-12)
    assert p_ff == pytest.approx(0.5, abs=1e-12)

    # SHAP attribution explains positive advantage for Fire vs Grass
    win_prob, attributions = model.explain_pair(
        decks["fire_deck"],
        decks["grass_deck"],
        catalog,
        top_k=5,
    )
    assert win_prob == pytest.approx(p_fg, abs=1e-12)
    assert len(attributions) > 0
    assert any(attr.direction == "positive" and attr.shap_value > 0 for attr in attributions)
    assert all(attr.label for attr in attributions)


def test_versioned_matchup_model_save_load_roundtrip_and_strict_contract_validation(
    tmp_path: Path,
) -> None:
    catalog = _make_rps_catalog()
    decks = _make_rps_decks()
    matches = _make_dated_rps_matches()
    model, report = evaluate_time_split_benchmark(
        matches,
        decks,
        catalog,
        test_fraction=0.25,
        random_state=7,
    )

    model_path = tmp_path / "model.joblib"
    model.save(model_path)
    loaded = SymmetricLightGBMModel.load(model_path)

    assert loaded.metadata.artifact_version == MATCHUP_MODEL_ARTIFACT_VERSION
    assert loaded.metadata.training_period.start_date == report.train_start_date
    assert loaded.metadata.training_period.end_date == report.train_end_date
    assert loaded.metadata.training_period.matches == report.n_train_matches
    assert loaded.metadata.benchmark == report
    assert loaded.win_prob(decks["fire_deck"], decks["grass_deck"], catalog) == pytest.approx(
        model.win_prob(decks["fire_deck"], decks["grass_deck"], catalog)
    )

    # 1. Corrupt file -> ModelArtifactError
    corrupt_path = tmp_path / "corrupt.joblib"
    corrupt_path.write_bytes(b"corrupt-binary-garbage")
    with pytest.raises(ModelArtifactError, match="invalid model artifact"):
        SymmetricLightGBMModel.load(corrupt_path)

    # 2. Unsupported artifact version (including legacy v1 and boolean)
    raw_blob = joblib.load(model_path)
    for bad_version in (1, 99, True):
        bad_ver_path = tmp_path / f"bad_ver_{bad_version}.joblib"
        joblib.dump({**raw_blob, "artifact_version": bad_version}, bad_ver_path)
        with pytest.raises(ModelArtifactError, match="unsupported model artifact version"):
            SymmetricLightGBMModel.load(bad_ver_path)

    # 3. Incompatible feature schema
    bad_schema_path = tmp_path / "bad_schema.joblib"
    joblib.dump({**raw_blob, "feature_schema": ["wrong_feature"]}, bad_schema_path)
    with pytest.raises(ModelArtifactError, match="incompatible feature schema"):
        SymmetricLightGBMModel.load(bad_schema_path)

    # 4. Missing training period metadata
    no_period_path = tmp_path / "no_period.joblib"
    blob_no_period = dict(raw_blob)
    del blob_no_period["training_period"]
    joblib.dump(blob_no_period, no_period_path)
    with pytest.raises(ModelArtifactError, match="training_period"):
        SymmetricLightGBMModel.load(no_period_path)

    # 5. Missing evaluation_metrics metadata
    no_eval_path = tmp_path / "no_eval.joblib"
    joblib.dump({**raw_blob, "evaluation_metrics": None}, no_eval_path)
    with pytest.raises(ModelArtifactError, match="evaluation_metrics"):
        SymmetricLightGBMModel.load(no_eval_path)


def _make_dated_rps_matches() -> list[MatchupRecord]:
    """Build multi-date non-transitive matches across 5 distinct tournament dates."""
    matches: list[MatchupRecord] = []
    idx = 0
    cycle = [
        ("fire_deck", "fire", "grass_deck", "grass"),
        ("grass_deck", "grass", "water_deck", "water"),
        ("water_deck", "water", "fire_deck", "fire"),
    ]
    tournament_specs = [
        ("t_d1_a", date(2026, 10, 1)),
        ("t_d1_b", date(2026, 10, 1)),
        ("t_d2", date(2026, 10, 8)),
        ("t_d3", date(2026, 10, 15)),
        ("t_d4", date(2026, 10, 22)),
        ("t_d5", date(2026, 10, 29)),
    ]
    for tid, tdate in tournament_specs:
        for rep in range(6):
            for winner_entry, winner_arch, loser_entry, loser_arch in cycle:
                idx += 1
                # Alternate who is side A so both labels (0 and 1) appear in test set
                if rep % 2 == 0:
                    entry_a, arch_a = winner_entry, winner_arch
                    entry_b, arch_b = loser_entry, loser_arch
                    a_won = True
                else:
                    entry_a, arch_a = loser_entry, loser_arch
                    entry_b, arch_b = winner_entry, winner_arch
                    a_won = False
                matches.append(
                    MatchupRecord(
                        match_id=f"{tid}_m_{idx}",
                        tournament_id=tid,
                        tournament_date=tdate,
                        entry_a_id=entry_a,
                        entry_b_id=entry_b,
                        archetype_a_id=arch_a,
                        archetype_b_id=arch_b,
                        a_won=a_won,
                    )
                )
    return matches


def test_time_based_split_enforces_strict_date_boundary_and_zero_tournament_leakage() -> None:
    matches = _make_dated_rps_matches()
    train_m, test_m = time_based_split(matches, test_fraction=0.25)

    assert len(train_m) > 0
    assert len(test_m) > 0
    assert max(m.tournament_date for m in train_m) < min(m.tournament_date for m in test_m)
    assert {m.tournament_id for m in train_m}.isdisjoint({m.tournament_id for m in test_m})

    # Explicit split_date places < split_date in train and >= split_date in test
    train_ex, test_ex = time_based_split(matches, split_date=date(2026, 10, 22))
    assert max(m.tournament_date for m in train_ex) == date(2026, 10, 15)
    assert min(m.tournament_date for m in test_ex) == date(2026, 10, 22)

    # Single-date dataset must raise ValueError instead of falling back to a leaky random split
    single_date_matches = [m for m in matches if m.tournament_date == date(2026, 10, 1)]
    with pytest.raises(ValueError, match="at least 2 distinct tournament dates"):
        time_based_split(single_date_matches)


def test_time_split_benchmark_reports_all_four_methods_and_lgbm_beats_linear_on_rps() -> None:
    catalog = _make_rps_catalog()
    decks = _make_rps_decks()
    matches = _make_dated_rps_matches()

    model, report = evaluate_time_split_benchmark(
        matches,
        decks,
        catalog,
        test_fraction=0.25,
        prior_strength=6.0,
        random_state=42,
    )

    assert date.fromisoformat(report.train_end_date) < date.fromisoformat(report.test_start_date)
    assert report.n_train_matches > 0
    assert report.n_test_matches > 0
    assert report.n_train_tournaments > 0
    assert report.n_test_tournaments > 0
    assert 0.0 <= report.unseen_archetype_pair_fraction <= 1.0

    for method_metrics in (
        report.raw_lookup,
        report.empirical_bayes,
        report.linear_baseline,
        report.lightgbm,
    ):
        assert method_metrics.auc is not None
        assert 0.0 <= method_metrics.auc <= 1.0
        assert method_metrics.log_loss >= 0.0
        assert 0.0 <= method_metrics.brier_score <= 1.0
        assert 0.0 <= method_metrics.accuracy <= 1.0

    # Non-transitive rock-paper-scissors: LightGBM beats linear feature-diff baseline decisively
    assert report.lightgbm.auc is not None and report.linear_baseline.auc is not None
    assert report.lightgbm.auc > 0.90
    assert report.lightgbm.log_loss < report.linear_baseline.log_loss - 0.2
    assert report.lightgbm.brier_score < report.linear_baseline.brier_score - 0.1
    assert model.metadata.benchmark == report


def test_train_and_save_from_gold_duckdb_produces_valid_versioned_artifact(
    tmp_path: Path,
) -> None:
    duckdb_path = build_synthetic_diagnosis_gold_duckdb(tmp_path / "gold_ml")
    model_path = tmp_path / "artifacts" / "model.joblib"

    model, report = train_and_save_from_duckdb(
        duckdb_path,
        model_path,
        prior_strength=6.0,
        random_state=42,
    )

    assert model_path.is_file()
    assert report.train_end_date == "2026-10-15"
    assert report.test_start_date == "2026-10-20"
    assert report.n_train_matches > 0
    assert report.n_test_matches > 0

    reloaded = SymmetricLightGBMModel.load(model_path)
    assert reloaded.metadata.artifact_version == MATCHUP_MODEL_ARTIFACT_VERSION
    assert reloaded.metadata.training_period.start_date == "2026-10-15"
    assert reloaded.metadata.training_period.end_date == "2026-10-20"
    assert reloaded.metadata.benchmark == report
    assert reloaded.metadata.feature_count == len(model.feature_schema)
