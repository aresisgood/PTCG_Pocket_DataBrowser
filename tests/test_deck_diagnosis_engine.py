"""Seam tests for AnalysisEngine stateless deck diagnosis (Gold DuckDB)."""

from __future__ import annotations

from pathlib import Path

import pytest

from analysis import (
    AnalysisEngine,
    DeckCardInput,
    DeckDiagnosisQuery,
)
from tests.dbt_helpers import build_synthetic_diagnosis_gold_duckdb


@pytest.fixture(scope="module")
def diagnosis_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_diagnosis_gold_duckdb(tmp_path_factory.mktemp("diagnosis_engine"))


def _valid_pikachu_cards(*, use_alt_art: bool = False) -> tuple[DeckCardInput, ...]:
    pika_ex_id = "A1-259" if use_alt_art else "A1-96"
    return (
        DeckCardInput(pika_ex_id, 2),
        DeckCardInput("A1-104", 2),
        DeckCardInput("A1-94", 2),
        DeckCardInput("A1-95", 2),
        DeckCardInput("P-A-7", 2),
        DeckCardInput("P-A-5", 2),
        DeckCardInput("A1-225", 2),
        DeckCardInput("P-A-2", 2),
        DeckCardInput("A2-150", 2),
        DeckCardInput("A1-223", 2),
    )


def test_rule_validator_intercepts_deck_size_name_limits_basic_and_unknown_cards(
    diagnosis_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(diagnosis_duckdb)

    # 1. Fewer than 20 cards
    too_few = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards()[:-1], format_era_id="B1")
    )
    assert too_few.validation.is_valid is False
    assert too_few.validation.total_cards == 18
    assert any(v.code == "invalid_deck_size" for v in too_few.validation.violations)
    assert too_few.archetype_id is None
    assert too_few.calibrated_win_rate is None
    assert too_few.confidence == "unknown"
    assert too_few.message is not None

    # 2. More than 20 cards
    too_many = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(*_valid_pikachu_cards(), DeckCardInput("A1-216", 1)),
            format_era_id="B1",
        )
    )
    assert too_many.validation.is_valid is False
    assert too_many.validation.total_cards == 21
    assert any(v.code == "invalid_deck_size" for v in too_many.validation.violations)

    # 3. Same Card Name across DISTINCT functional Cards (A1-94 60HP + A2-50 70HP = 3 Pikachu)
    cross_card_name_violation = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("A1-96", 2),
                DeckCardInput("A1-104", 2),
                DeckCardInput("A1-94", 2),
                DeckCardInput("A2-50", 1),
                DeckCardInput("A1-95", 1),
                DeckCardInput("P-A-7", 2),
                DeckCardInput("P-A-5", 2),
                DeckCardInput("A1-225", 2),
                DeckCardInput("P-A-2", 2),
                DeckCardInput("A2-150", 2),
                DeckCardInput("A1-223", 2),
            ),
            format_era_id="B1",
        )
    )
    assert cross_card_name_violation.validation.is_valid is False
    assert cross_card_name_violation.validation.total_cards == 20
    name_violations = [
        v for v in cross_card_name_violation.validation.violations
        if v.code == "card_name_limit_exceeded"
    ]
    assert len(name_violations) == 1
    assert name_violations[0].card_name == "Pikachu"
    assert name_violations[0].actual == 3
    assert name_violations[0].expected == 2

    # 4. Same Card Name across alt-art Card Prints (A1-96 + A1-259 = 3 Pikachu ex)
    alt_art_limit_violation = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("A1-96", 2),
                DeckCardInput("A1-259", 1),
                DeckCardInput("A1-104", 1),
                DeckCardInput("A1-94", 2),
                DeckCardInput("A1-95", 2),
                DeckCardInput("P-A-7", 2),
                DeckCardInput("P-A-5", 2),
                DeckCardInput("A1-225", 2),
                DeckCardInput("P-A-2", 2),
                DeckCardInput("A2-150", 2),
                DeckCardInput("A1-223", 2),
            ),
            format_era_id="B1",
        )
    )
    assert alt_art_limit_violation.validation.is_valid is False
    alt_name_violations = [
        v for v in alt_art_limit_violation.validation.violations
        if v.code == "card_name_limit_exceeded"
    ]
    assert len(alt_name_violations) == 1
    assert alt_name_violations[0].card_name == "Pikachu ex"
    assert alt_name_violations[0].actual == 3

    # 5. Missing Basic Pokemon (Stage 1 Raichu + 18 Trainers = 20 cards, 0 Basic)
    no_basic = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("A1-95", 2),
                DeckCardInput("P-A-7", 2),
                DeckCardInput("P-A-5", 2),
                DeckCardInput("A1-225", 2),
                DeckCardInput("A1-216", 2),
                DeckCardInput("A1-223", 2),
                DeckCardInput("P-A-1", 2),
                DeckCardInput("P-A-2", 2),
                DeckCardInput("A2-150", 2),
                DeckCardInput("A1a-68", 2),
            ),
            format_era_id="B1",
        )
    )
    assert no_basic.validation.is_valid is False
    assert no_basic.validation.basic_pokemon_count == 0
    assert any(v.code == "missing_basic_pokemon" for v in no_basic.validation.violations)

    # 6. Unknown card identifier
    unknown_card = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(*_valid_pikachu_cards()[:-1], DeckCardInput("Z9-999", 2)),
            format_era_id="B1",
        )
    )
    assert unknown_card.validation.is_valid is False
    assert unknown_card.validation.total_cards == 20
    assert unknown_card.validation.known_cards == 18
    unknown_violations = [
        v for v in unknown_card.validation.violations if v.code == "unknown_card"
    ]
    assert len(unknown_violations) == 1
    assert unknown_violations[0].identifier == "Z9-999"


def test_alt_art_and_mixed_prints_produce_identical_diagnosis_to_regular_print(
    diagnosis_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(diagnosis_duckdb)

    regular = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(use_alt_art=False), format_era_id="B1")
    )
    alt_art = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(use_alt_art=True), format_era_id="B1")
    )
    reprint = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(DeckCardInput("A2-96", 2), *_valid_pikachu_cards()[1:]),
            format_era_id="B1",
        )
    )
    mixed = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("A1-96", 1),
                DeckCardInput("A1-259", 1),
                *_valid_pikachu_cards()[1:],
            ),
            format_era_id="B1",
        )
    )

    assert regular.validation.is_valid is True
    assert alt_art.validation.is_valid is True
    assert reprint.validation.is_valid is True
    assert mixed.validation.is_valid is True

    # Mixed alt-art + regular prints collapse to a single Card with count 2
    pika_card = next(c for c in mixed.normalized_cards if c.card_name == "Pikachu ex")
    assert pika_card.count == 2
    assert pika_card.canonical_print_id == "A1-96"
    assert pika_card.source_identifiers == ("A1-96", "A1-259")

    assert regular.archetype_id == "pikachu-ex"
    assert regular.archetype_name == "Pikachu ex"
    for variant in (alt_art, reprint, mixed):
        assert variant.archetype_id == regular.archetype_id
        assert variant.similarity == pytest.approx(regular.similarity)
        assert variant.calibrated_win_rate == pytest.approx(regular.calibrated_win_rate)
        assert variant.meta_coverage == pytest.approx(regular.meta_coverage)
        assert variant.supporting_matches == regular.supporting_matches
        assert variant.confidence == regular.confidence
        assert variant.best_matchups == regular.best_matchups
        assert variant.worst_matchups == regular.worst_matchups


def test_weighted_classification_prioritizes_high_adoption_core_over_low_adoption_tech(
    diagnosis_duckdb: Path,
) -> None:
    engine = AnalysisEngine.from_duckdb(diagnosis_duckdb)

    # Identical 18-card neutral shell not present in pikachu-ex consensus
    neutral_shell = (
        DeckCardInput("B1-30", 2),
        DeckCardInput("C1-1", 2),
        DeckCardInput("B1-10", 2),
        DeckCardInput("B1-11", 2),
        DeckCardInput("B1-20", 2),
        DeckCardInput("B1-21", 2),
        DeckCardInput("P-A-1", 2),
        DeckCardInput("A1a-68", 2),
        DeckCardInput("A2-147", 2),
    )
    # Only difference: 2x Pikachu ex (100% adoption in pikachu-ex) vs 2x Red Card (16.7% adoption)
    with_core = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(DeckCardInput("A1-96", 2), *neutral_shell),
            format_era_id="B1",
        )
    )
    with_tech = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(DeckCardInput("A1-216", 2), *neutral_shell),
            format_era_id="B1",
        )
    )

    core_pika = next(c for c in with_core.candidates if c.archetype_id == "pikachu-ex")
    tech_pika = next(c for c in with_tech.candidates if c.archetype_id == "pikachu-ex")
    assert core_pika.similarity > tech_pika.similarity


def test_calibrated_prediction_uses_eb_weighting_excludes_mirrors_and_honors_policy(
    diagnosis_duckdb: Path,
) -> None:
    from analysis import PredictionPolicy, empirical_bayes_win_rate

    engine = AnalysisEngine.from_duckdb(
        diagnosis_duckdb,
        policy=PredictionPolicy(
            high_confidence_games=40,
            high_confidence_coverage=0.8,
            medium_confidence_games=20,
            medium_confidence_coverage=0.5,
        ),
    )

    result = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(), format_era_id="B1")
    )

    # Independent hand-computed expectations from synthetic fixture (prior = 6.0):
    # pikachu-ex vs charizard-ex (3 entries): 18W-2L, 1D -> EB = (18 + 3) / (20 + 6) = 21/26
    # pikachu-ex vs darkrai-ex (5 entries): 9W-21L -> EB = (9 + 3) / (30 + 6) = 12/36
    # snorlax-stall (1 entry): 0 matches -> uncovered; total non-mirror entries = 3 + 5 + 1 = 9
    expected_vs_charizard = empirical_bayes_win_rate(18, 20, prior_strength=6.0)
    expected_vs_darkrai = empirical_bayes_win_rate(9, 30, prior_strength=6.0)
    expected_weighted = (3 * expected_vs_charizard + 5 * expected_vs_darkrai) / 8

    assert result.format_era_id == "B1"
    assert result.era_name == "Shining Horizon"
    assert result.prior_strength == pytest.approx(6.0)
    assert result.supporting_matches == 50
    assert result.meta_coverage == pytest.approx(8 / 9)
    assert result.calibrated_win_rate == pytest.approx(expected_weighted)
    assert result.confidence == "high"
    assert result.ml_available is False
    assert result.ml_win_rate is None
    assert result.ml_message is not None

    # Best & worst exclude Mirror Match (pikachu-ex)
    assert [m.opponent_archetype_id for m in result.best_matchups] == [
        "charizard-ex",
        "darkrai-ex",
    ]
    assert [m.opponent_archetype_id for m in result.worst_matchups] == [
        "darkrai-ex",
        "charizard-ex",
    ]
    best = result.best_matchups[0]
    assert best.calibrated_win_rate == pytest.approx(expected_vs_charizard)
    assert best.ci_lower < best.calibrated_win_rate < best.ci_upper
    assert best.draws == 1
    assert best.draw_rate == pytest.approx(1 / 21)

    # Major tier filter restricts darkrai-ex matchup to 3W-17L (4 entries) & charizard-ex 18W-2L (3)
    major_only = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=_valid_pikachu_cards(),
            format_era_id="B1",
            tournament_tier="Major",
        )
    )
    major_darkrai = empirical_bayes_win_rate(3, 20, prior_strength=6.0)
    expected_major = (3 * expected_vs_charizard + 4 * major_darkrai) / 7
    assert major_only.supporting_matches == 40
    assert major_only.calibrated_win_rate == pytest.approx(expected_major)


def test_unmatched_deck_zero_sample_archetype_and_empty_era_report_clear_confidence_messages(
    diagnosis_duckdb: Path,
) -> None:
    from analysis import AnalysisArtifactError, PredictionPolicy

    # 1. Unmatched homebrew deck (high similarity threshold forces no match)
    strict_engine = AnalysisEngine.from_duckdb(
        diagnosis_duckdb,
        policy=PredictionPolicy(similarity_threshold=0.95),
    )
    homebrew = strict_engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("C1-1", 2),
                DeckCardInput("B1-30", 2),
                DeckCardInput("A1-94", 2),
                DeckCardInput("A1-95", 2),
                DeckCardInput("A2-147", 2),
                DeckCardInput("A2-148", 2),
                DeckCardInput("A1-216", 2),
                DeckCardInput("A1a-68", 2),
                DeckCardInput("P-A-1", 2),
                DeckCardInput("A1-223", 2),
            ),
            format_era_id="B1",
        )
    )
    assert homebrew.validation.is_valid is True
    assert homebrew.archetype_id is None
    assert homebrew.calibrated_win_rate is None
    assert homebrew.confidence == "unknown"
    assert homebrew.message is not None and "原型" in homebrew.message

    # 2. Matched archetype with 0 non-mirror matches (snorlax-stall)
    engine = AnalysisEngine.from_duckdb(diagnosis_duckdb)
    snorlax_deck = (
        DeckCardInput("B1-30", 2),
        DeckCardInput("P-A-1", 2),
        DeckCardInput("A1a-68", 2),
        DeckCardInput("A2-147", 2),
        DeckCardInput("A2-148", 2),
        DeckCardInput("A1-216", 2),
        DeckCardInput("P-A-7", 2),
        DeckCardInput("P-A-5", 2),
        DeckCardInput("A1-225", 2),
        DeckCardInput("P-A-2", 2),
    )
    zero_sample = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=snorlax_deck, format_era_id="B1")
    )
    assert zero_sample.archetype_id == "snorlax-stall"
    assert zero_sample.similarity == pytest.approx(1.0)
    assert zero_sample.calibrated_win_rate is None
    assert zero_sample.supporting_matches == 0
    assert zero_sample.confidence == "unknown"
    assert zero_sample.message is not None and "樣本" in zero_sample.message

    # 3. Empty Format Era C1
    empty_era = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(), format_era_id="C1")
    )
    assert empty_era.archetype_id is None
    assert empty_era.calibrated_win_rate is None
    assert empty_era.confidence == "unknown"
    assert empty_era.message is not None

    # 4. allow_invalid_deck_prediction=True still classifies & predicts despite rule violation
    preview = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=_valid_pikachu_cards()[:-1],
            format_era_id="B1",
            allow_invalid_deck_prediction=True,
        )
    )
    assert preview.validation.is_valid is False
    assert preview.archetype_id == "pikachu-ex"
    assert preview.calibrated_win_rate is not None

    # 5. Diagnosis options & missing marts error
    opts = engine.deck_diagnosis_options()
    assert opts.default_format_era_id == "B1"
    assert [e.format_era_id for e in opts.eras] == ["A1", "A1a", "A2", "B1", "C1"]

    import duckdb

    bad_db = diagnosis_duckdb.parent / "card_only_diag.duckdb"
    with duckdb.connect(str(bad_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    bad_engine = AnalysisEngine.from_duckdb(bad_db)
    with pytest.raises(AnalysisArtifactError):
        bad_engine.deck_diagnosis_options()
    with pytest.raises(AnalysisArtifactError):
        bad_engine.diagnose_deck(DeckDiagnosisQuery(cards=_valid_pikachu_cards()))


def test_parse_decklist_text_and_url_share_param_roundtrip() -> None:
    from analysis import (
        decode_deck_share_param,
        encode_deck_share_param,
        parse_decklist_text,
    )

    pasted = """
    Pokémon: 6
    2 Pikachu ex A1 96
    2 Zapdos ex (A1-104)
    1x Pikachu A1 94
    A2-50:1
    2 A1 96

    Trainer: 6
    2 Professor's Research P-A 7
    2 P-A 7
    2 Leaf A1a 68
    A1-225 x2
    # comment line
    Total Cards: 12
    0 Pikachu ex A1 96
    not a valid card line at all
    """
    parsed = parse_decklist_text(pasted)
    assert parsed.cards == (
        DeckCardInput("A1-96", 2),
        DeckCardInput("A1-104", 2),
        DeckCardInput("A1-94", 1),
        DeckCardInput("A2-50", 1),
        DeckCardInput("A1-96", 2),
        DeckCardInput("P-A-7", 2),
        DeckCardInput("P-A-7", 2),
        DeckCardInput("A1a-68", 2),
        DeckCardInput("A1-225", 2),
    )
    assert parsed.unparsed_lines == (
        "0 Pikachu ex A1 96",
        "not a valid card line at all",
    )

    encoded = encode_deck_share_param(parsed.cards)
    assert encoded == "A1-96:4,A1-104:2,A1-94:1,A2-50:1,P-A-7:4,A1a-68:2,A1-225:2"
    assert decode_deck_share_param(encoded) == (
        DeckCardInput("A1-96", 4),
        DeckCardInput("A1-104", 2),
        DeckCardInput("A1-94", 1),
        DeckCardInput("A2-50", 1),
        DeckCardInput("P-A-7", 4),
        DeckCardInput("A1a-68", 2),
        DeckCardInput("A1-225", 2),
    )
    assert decode_deck_share_param("A1-96:2,bad:zero:0,A1-225") == (
        DeckCardInput("A1-96", 2),
        DeckCardInput("A1-225", 1),
    )


def test_diagnose_deck_with_loaded_matchup_model_returns_ml_prediction_shap_and_homebrew_support(
    diagnosis_duckdb: Path,
    tmp_path: Path,
) -> None:
    from analysis import PredictionPolicy
    from analysis.matchup_model import MATCHUP_MODEL_ARTIFACT_VERSION, train_and_save_from_duckdb

    model_path = tmp_path / "model.joblib"
    _model, report = train_and_save_from_duckdb(
        diagnosis_duckdb,
        model_path,
        prior_strength=6.0,
        random_state=42,
    )

    engine = AnalysisEngine.from_duckdb(diagnosis_duckdb, model_path=model_path)
    regular = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(use_alt_art=False), format_era_id="B1")
    )
    alt_art = engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(use_alt_art=True), format_era_id="B1")
    )

    assert regular.ml_available is True
    assert regular.ml_win_rate is not None
    assert 0.0 <= regular.ml_win_rate <= 1.0
    assert regular.ml_opponents_evaluated >= 2
    assert regular.ml_meta_coverage > 0.0
    assert len(regular.ml_shap_attributions) > 0
    assert all(attr.label for attr in regular.ml_shap_attributions)
    assert regular.ml_model_metadata is not None
    assert regular.ml_model_metadata.artifact_version == MATCHUP_MODEL_ARTIFACT_VERSION
    assert regular.ml_model_metadata.benchmark == report
    assert regular.ml_message is not None

    # Alt-art normalization preserves identical ML prediction and SHAP attributions
    assert alt_art.ml_win_rate == pytest.approx(regular.ml_win_rate, abs=1e-12)
    assert alt_art.ml_shap_attributions == regular.ml_shap_attributions

    # Unmatched homebrew deck still receives ML prediction & SHAP attributions
    strict_engine = AnalysisEngine.from_duckdb(
        diagnosis_duckdb,
        model_path=model_path,
        policy=PredictionPolicy(similarity_threshold=0.95),
    )
    homebrew = strict_engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=(
                DeckCardInput("C1-1", 2),
                DeckCardInput("B1-30", 2),
                DeckCardInput("A1-94", 2),
                DeckCardInput("A1-95", 2),
                DeckCardInput("A2-147", 2),
                DeckCardInput("A2-148", 2),
                DeckCardInput("A1-216", 2),
                DeckCardInput("A1a-68", 2),
                DeckCardInput("P-A-1", 2),
                DeckCardInput("A1-223", 2),
            ),
            format_era_id="B1",
        )
    )
    assert homebrew.validation.is_valid is True
    assert homebrew.archetype_id is None
    assert homebrew.calibrated_win_rate is None
    assert homebrew.ml_available is True
    assert homebrew.ml_win_rate is not None
    assert 0.0 <= homebrew.ml_win_rate <= 1.0
    assert len(homebrew.ml_shap_attributions) > 0


def test_analysis_engine_degrades_when_model_missing_and_fails_on_corrupt_or_incompatible_model(
    diagnosis_duckdb: Path,
    tmp_path: Path,
) -> None:
    import joblib

    from analysis import ModelArtifactError

    # 1. Missing model path -> graceful degradation
    missing_engine = AnalysisEngine.from_duckdb(
        diagnosis_duckdb,
        model_path=tmp_path / "does_not_exist.joblib",
    )
    degraded = missing_engine.diagnose_deck(
        DeckDiagnosisQuery(cards=_valid_pikachu_cards(), format_era_id="B1")
    )
    assert degraded.ml_available is False
    assert degraded.ml_win_rate is None
    assert degraded.ml_shap_attributions == ()
    assert degraded.ml_model_metadata is None
    assert degraded.ml_message is not None

    # 2. Present corrupt model -> explicit ModelArtifactError
    corrupt_path = tmp_path / "corrupt.joblib"
    corrupt_path.write_bytes(b"corrupt")
    with pytest.raises(ModelArtifactError, match="invalid model artifact"):
        AnalysisEngine.from_duckdb(diagnosis_duckdb, model_path=corrupt_path)

    # 3. Incompatible version (legacy v1) -> explicit ModelArtifactError
    v1_path = tmp_path / "legacy_v1.joblib"
    joblib.dump(
        {"artifact_version": 1, "feature_schema": [], "pipe": None, "features": {}},
        v1_path,
    )
    with pytest.raises(ModelArtifactError, match="unsupported model artifact version"):
        AnalysisEngine.from_duckdb(diagnosis_duckdb, model_path=v1_path)
