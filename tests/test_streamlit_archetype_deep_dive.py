"""Seam tests for Streamlit Archetype Deep-Dive page via AppTest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from project_config import ROOT
from tests.dbt_helpers import build_synthetic_deep_dive_gold_duckdb

APP_MAIN = ROOT / "app" / "main.py"


@pytest.fixture(scope="module")
def deep_dive_app_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_deep_dive_gold_duckdb(tmp_path_factory.mktemp("streamlit_deep_dive"))


def _plotly_specs(at: AppTest) -> list[dict[str, Any]]:
    charts = at.get("plotly_chart")
    return [json.loads(chart.proto.spec) for chart in charts]


def _trace_y_labels(spec: dict[str, Any]) -> set[str]:
    labels: set[str] = set()
    for trace in spec.get("data", []):
        for label in trace.get("y", []):
            labels.add(str(label))
    return labels


def test_archetype_deep_dive_switches_archetype_renders_consensus_and_lift_charts(
    deep_dive_app_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(deep_dive_app_duckdb))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/archetype_deep_dive.py").run()

    assert not at.exception
    assert any("原型深潛" in str(t.value) for t in at.title)

    # 1. Default Era B1, Archetype pikachu-ex renders Consensus bar chart + Tech Card Lift chart
    specs = _plotly_specs(at)
    assert len(specs) == 2

    consensus_spec = specs[0]
    assert consensus_spec["data"][0]["type"] == "bar"
    assert _trace_y_labels(consensus_spec) == {"Pikachu ex", "Sabrina", "Zapdos ex", "Red Card"}

    lift_spec = specs[1]
    assert lift_spec["data"][0]["type"] == "scatter"
    assert "error_x" in lift_spec["data"][0]
    assert _trace_y_labels(lift_spec) == {"Zapdos ex", "Sabrina", "Red Card"}
    shapes = lift_spec["layout"].get("shapes", [])
    assert any(s.get("x0") == 0 and s.get("x1") == 0 for s in shapes)

    # 2. Switch Lift metric to Top Cut Lift
    at.selectbox(key="deep_dive_lift_metric").select("top_cut_rate_lift").run()
    assert not at.exception
    top_cut_spec = _plotly_specs(at)[1]
    assert "Top Cut" in top_cut_spec["layout"]["xaxis"]["title"]["text"]

    # 3. Tighten minimum sample filter -> excludes small-sample Red Card (n=1, 2 matches)
    at.selectbox(key="deep_dive_lift_metric").select("win_rate_lift").run()
    at.selectbox(key="deep_dive_min_entries").select(2).run()
    at.selectbox(key="deep_dive_min_matches").select(5).run()
    assert not at.exception
    filtered_lift_spec = _plotly_specs(at)[1]
    assert _trace_y_labels(filtered_lift_spec) == {"Zapdos ex", "Sabrina"}

    # 4. Switch Archetype to darkrai-ex -> updates both Consensus & Lift charts
    at.selectbox(key="deep_dive_min_entries").select(1).run()
    at.selectbox(key="deep_dive_min_matches").select(1).run()
    at.selectbox(key="deep_dive_archetype").select("darkrai-ex").run()
    assert not at.exception
    darkrai_specs = _plotly_specs(at)
    assert len(darkrai_specs) == 2
    assert _trace_y_labels(darkrai_specs[0]) == {"Darkrai ex", "Sabrina"}
    assert _trace_y_labels(darkrai_specs[1]) == {"Sabrina"}

    # 5. Switch to empty Format Era C1 -> graceful empty state
    at.selectbox(key="deep_dive_era").select("C1").run()
    assert not at.exception
    assert len(_plotly_specs(at)) == 0
    assert len(at.info) >= 1


def test_archetype_deep_dive_handles_missing_duckdb_and_missing_marts_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/archetype_deep_dive.py").run()
    assert not at.exception
    assert len(at.error) >= 1

    card_only_db = tmp_path / "card_only.duckdb"
    with duckdb.connect(str(card_only_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(card_only_db))
    at_missing = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at_missing.run()
    at_missing.switch_page("pages/archetype_deep_dive.py").run()
    assert not at_missing.exception
    assert len(at_missing.error) >= 1
