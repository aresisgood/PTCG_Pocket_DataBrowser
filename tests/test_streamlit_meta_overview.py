"""Seam tests for Streamlit Meta Overview page via AppTest."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from project_config import ROOT
from tests.dbt_helpers import build_synthetic_meta_gold_duckdb

APP_MAIN = ROOT / "app" / "main.py"


@pytest.fixture(scope="module")
def meta_app_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_meta_gold_duckdb(tmp_path_factory.mktemp("streamlit_meta_gold"))


def _plotly_specs(at: AppTest) -> list[dict[str, Any]]:
    charts = at.get("plotly_chart")
    return [json.loads(chart.proto.spec) for chart in charts]


def test_meta_overview_renders_quadrant_scatter_weekly_trends_and_empty_state(
    meta_app_gold_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(meta_app_gold_duckdb))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()

    assert not at.exception
    assert any("環境總覽" in str(t.value) for t in at.title)

    # 1. Both Plotly figures render: Meta four-quadrant scatter + Weekly trend line chart
    specs = _plotly_specs(at)
    assert len(specs) == 2

    quadrant_spec = specs[0]
    quadrant_trace = quadrant_spec["data"][0]
    assert quadrant_trace["type"] == "scatter"
    assert "markers" in quadrant_trace["mode"]
    assert set(quadrant_trace["text"]) == {"Pikachu ex", "Darkrai ex", "Mewtwo ex"}
    shapes = quadrant_spec["layout"].get("shapes", [])
    assert any(s.get("y0") == 50 and s.get("y1") == 50 for s in shapes)

    # Trend chart keeps strict chronological X-axis order and explicit None for missing weeks
    trend_spec = specs[1]
    assert len(trend_spec["data"]) == 3
    expected_weeks = ["2026/10/05", "2026/10/19", "2026/10/26"]
    assert trend_spec["layout"]["xaxis"]["categoryarray"] == expected_weeks
    traces_by_name = {trace["name"]: trace for trace in trend_spec["data"]}
    assert traces_by_name["Mewtwo ex"]["x"] == expected_weeks
    assert traces_by_name["Mewtwo ex"]["y"][0] is None

    # 2. Switch trend metric to Non-Mirror Win Rate
    at.selectbox(key="meta_trend_metric").select("non_mirror_win_rate").run()
    assert not at.exception
    updated_trend_spec = _plotly_specs(at)[1]
    assert "Non-Mirror Win Rate" in updated_trend_spec["layout"]["yaxis"]["title"]["text"]

    # 3. Slice by phase = top_cut -> renders cleanly
    at.selectbox(key="meta_phase").select("top_cut").run()
    assert not at.exception
    assert len(_plotly_specs(at)) == 2

    # 4. Slice by tier = Major + window = 7d -> empty result graceful degradation
    at.selectbox(key="meta_phase").select("all").run()
    at.selectbox(key="meta_tier").select("Major").run()
    at.selectbox(key="meta_window").select(7).run()
    assert not at.exception
    assert len(_plotly_specs(at)) == 0
    assert len(at.info) >= 1
    assert "查無符合條件" in str(at.info[0].value)

    # 5. Switch to empty Format Era C1 -> graceful empty state
    at.selectbox(key="meta_tier").select("all").run()
    at.selectbox(key="meta_window").select(None).run()
    at.selectbox(key="meta_era").select("C1").run()
    assert not at.exception
    assert len(_plotly_specs(at)) == 0
    assert len(at.info) >= 1


def test_meta_overview_handles_missing_duckdb_and_missing_meta_tables_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Missing DuckDB file
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    assert not at.exception
    assert len(at.error) >= 1

    # Card-only DuckDB missing mart_meta_summary must render graceful st.error, not crash
    card_only_db = tmp_path / "card_only.duckdb"
    with duckdb.connect(str(card_only_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(card_only_db))
    at_missing_meta = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at_missing_meta.run()
    assert not at_missing_meta.exception
    assert len(at_missing_meta.error) >= 1
