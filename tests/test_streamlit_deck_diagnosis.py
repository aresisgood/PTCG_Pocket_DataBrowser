"""Seam tests for Streamlit Deck Diagnosis Room page via AppTest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from analysis import DeckCardInput, encode_deck_share_param
from project_config import ROOT
from tests.dbt_helpers import build_synthetic_diagnosis_gold_duckdb

APP_MAIN = ROOT / "app" / "main.py"

_VALID_PIKACHU_TEXT = "\n".join(
    [
        "Pokémon: 8",
        "2 Pikachu ex A1 259",
        "2 Zapdos ex A1 104",
        "2 Pikachu A1 94",
        "2 Raichu A1 95",
        "Trainer: 12",
        "2 Professor's Research P-A 7",
        "2 Poke Ball P-A 5",
        "2 Sabrina A1 225",
        "2 X Speed P-A 2",
        "2 Cyrus A2 150",
        "2 Giovanni A1 223",
    ]
)

_INVALID_DECK_TEXT = "\n".join(
    [
        "2 Pikachu A1 94",
        "1 Pikachu A2 50",
        "2 Z9-999",
    ]
)


@pytest.fixture(scope="module")
def diagnosis_app_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_diagnosis_gold_duckdb(tmp_path_factory.mktemp("streamlit_diagnosis"))


def _plotly_specs(at: AppTest) -> list[dict[str, Any]]:
    charts = at.get("plotly_chart")
    return [json.loads(chart.proto.spec) for chart in charts]


def test_deck_diagnosis_page_paste_import_rules_calibrated_results_and_ml_degradation(
    diagnosis_app_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(diagnosis_app_duckdb))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/deck_diagnosis.py").run()

    assert not at.exception
    assert any("牌組診斷室" in str(t.value) for t in at.title)

    # 1. Paste an invalid deck -> shows rule violations (deck size, Card Name > 2, unknown card)
    at.text_area(key="diag_paste_text").set_value(_INVALID_DECK_TEXT).run()
    at.button(key="diag_import_button").click().run()
    assert not at.exception
    error_text = "\n".join(str(e.value) for e in at.error)
    assert "20" in error_text
    assert "Pikachu" in error_text
    assert "Z9-999" in error_text

    # 2. Paste a valid 20-card Pikachu ex deck (using alt-art A1-259) -> passes & renders EB results
    at.text_area(key="diag_paste_text").set_value(_VALID_PIKACHU_TEXT).run()
    at.button(key="diag_import_button").click().run()
    assert not at.exception
    assert len(at.error) == 0
    assert any("通過" in str(s.value) for s in at.success)

    # Metrics show identified Archetype, EB calibrated win rate, coverage, confidence
    metric_values = [str(m.value) for m in at.metric]
    assert any("Pikachu ex" in v for v in metric_values)
    assert any("%" in v for v in metric_values)

    # Calibrated matchup chart rendered
    specs = _plotly_specs(at)
    assert len(specs) >= 1
    assert specs[0]["data"][0]["type"] == "scatter"
    assert "error_x" in specs[0]["data"][0]

    # Graceful degradation notice when ML model is absent
    info_text = "\n".join(str(i.value) for i in at.info)
    assert "ML" in info_text

    # 3. Clear deck resets count immediately to 0 / 20, then card picker adds & removes a card
    at.button(key="diag_clear_deck").click().run()
    assert not at.exception
    assert any("0 / 20 張" in str(m.value) for m in at.markdown)

    at.text_input(key="diag_picker_query").set_value("Darkrai").run()
    at.button(key="diag_add_card").click().run()
    assert not at.exception
    # Added 2 cards (default count=2), so rule validator reports 2 / 20 cards
    assert any("2 張" in str(e.value) for e in at.error)

    at.button(key="diag_remove_card_button").click().run()
    assert not at.exception
    assert any("0 / 20 張" in str(m.value) for m in at.markdown)


def test_deck_diagnosis_page_restores_stateless_deck_from_url_query_params(
    diagnosis_app_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(diagnosis_app_duckdb))
    shared_cards = (
        DeckCardInput("A1-96", 2),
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
    deck_param = encode_deck_share_param(shared_cards)

    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.query_params["deck"] = deck_param
    at.query_params["era"] = "B1"
    at.run()
    at.switch_page("pages/deck_diagnosis.py").run()

    assert not at.exception
    assert len(at.error) == 0
    assert any("通過" in str(s.value) for s in at.success)
    assert any("Pikachu ex" in str(m.value) for m in at.metric)


def test_deck_diagnosis_page_handles_missing_duckdb_and_missing_marts_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/deck_diagnosis.py").run()
    assert not at.exception
    assert len(at.error) >= 1

    card_only_db = tmp_path / "card_only.duckdb"
    with duckdb.connect(str(card_only_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(card_only_db))
    at_missing = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at_missing.run()
    at_missing.switch_page("pages/deck_diagnosis.py").run()
    assert not at_missing.exception
    assert len(at_missing.error) >= 1


def test_deck_diagnosis_page_renders_ml_prediction_honest_limitations_and_shap_chart(
    diagnosis_app_duckdb: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis.matchup_model import train_and_save_from_duckdb

    model_path = tmp_path / "model.joblib"
    train_and_save_from_duckdb(
        diagnosis_app_duckdb,
        model_path,
        prior_strength=6.0,
        random_state=42,
    )

    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(diagnosis_app_duckdb))
    monkeypatch.setenv("PTCG_MODEL_PATH", str(model_path))

    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/deck_diagnosis.py").run()
    assert not at.exception

    at.text_area(key="diag_paste_text").set_value(_VALID_PIKACHU_TEXT).run()
    at.button(key="diag_import_button").click().run()

    assert not at.exception
    assert len(at.error) == 0

    metric_labels = [str(m.label) for m in at.metric]
    assert "ML 預估環境勝率" in metric_labels
    ml_metric = next(m for m in at.metric if str(m.label) == "ML 預估環境勝率")
    assert "%" in str(ml_metric.value)

    # Honest limitations notice is clearly displayed
    notice_text = "\n".join(
        [*(str(i.value) for i in at.info), *(str(c.value) for c in at.caption)]
    )
    assert "誠實限制標註" in notice_text

    # Top SHAP horizontal bar chart rendered alongside calibrated matchup scatter chart
    specs = _plotly_specs(at)
    bar_specs = [
        spec
        for spec in specs
        if spec.get("data")
        and spec["data"][0].get("type") == "bar"
        and spec["data"][0].get("orientation") == "h"
    ]
    assert len(bar_specs) >= 1
    assert len(bar_specs[0]["data"][0]["y"]) >= 1


def test_deck_diagnosis_page_surfaces_explicit_error_when_model_artifact_is_corrupt(
    diagnosis_app_duckdb: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corrupt_model = tmp_path / "corrupt_model.joblib"
    corrupt_model.write_bytes(b"not-a-valid-joblib-model")

    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(diagnosis_app_duckdb))
    monkeypatch.setenv("PTCG_MODEL_PATH", str(corrupt_model))

    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    # Non-ML pages remain unaffected even when the optional ML artifact is corrupt
    assert not at.exception
    assert len(at.error) == 0

    at.switch_page("pages/deck_diagnosis.py").run()

    assert not at.exception
    assert len(at.error) >= 1
    assert any("模型" in str(e.value) or "model" in str(e.value).lower() for e in at.error)
