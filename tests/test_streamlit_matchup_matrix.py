"""Seam tests for Streamlit Matchup Matrix heatmap page via AppTest."""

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
def matchup_app_gold_duckdb(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_synthetic_meta_gold_duckdb(tmp_path_factory.mktemp("streamlit_matchup_gold"))


def _plotly_specs(at: AppTest) -> list[dict[str, Any]]:
    charts = at.get("plotly_chart")
    return [json.loads(chart.proto.spec) for chart in charts]


def test_matchup_matrix_renders_interactive_heatmap_hover_info_filters_and_empty_state(
    matchup_app_gold_duckdb: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(matchup_app_gold_duckdb))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/matchup_matrix.py").run()

    assert not at.exception
    assert any("對戰矩陣" in str(t.value) for t in at.title)

    # 1. Interactive Plotly heatmap renders with 3x3 Top Archetypes
    specs = _plotly_specs(at)
    assert len(specs) == 1
    trace = specs[0]["data"][0]
    assert trace["type"] == "heatmap"
    assert trace["x"] == ["Pikachu ex", "Darkrai ex", "Mewtwo ex"]
    assert trace["y"] == ["Pikachu ex", "Darkrai ex", "Mewtwo ex"]

    z_grid = trace["z"]
    hover_grid = trace["hovertext"]
    assert len(z_grid) == 3
    assert all(len(row) == 3 for row in z_grid)

    # Diagonal Mirror Match cells fixed at 50% with Mirror Match count in hover
    for idx in range(3):
        assert z_grid[idx][idx] == pytest.approx(50.0)
        assert "Mirror Match" in hover_grid[idx][idx]
        assert "Mirror Match 場數" in hover_grid[idx][idx]
    assert "1 場" in hover_grid[0][0]  # Pikachu ex has 1 mirror match in B1

    # Non-mirror cell hover displays raw games, calibrated win rate, and Wilson 95% CI
    pika_vs_mew_hover = hover_grid[0][2]
    assert "Pikachu ex vs. Mewtwo ex" in pika_vs_mew_hover
    assert "校準勝率" in pika_vs_mew_hover
    assert "57.1%" in pika_vs_mew_hover  # (1 + 3) / (1 + 6) = 4/7
    assert "95% 信賴區間" in pika_vs_mew_hover
    assert "原始場數" in pika_vs_mew_hover
    assert "2 場" in pika_vs_mew_hover

    # 2. Filter by Top N = 2 shrinks heatmap to 2x2
    at.slider(key="matchup_top_n").set_value(2).run()
    assert not at.exception
    top2_trace = _plotly_specs(at)[0]["data"][0]
    assert top2_trace["x"] == ["Pikachu ex", "Darkrai ex"]
    assert top2_trace["y"] == ["Pikachu ex", "Darkrai ex"]
    assert len(top2_trace["z"]) == 2

    # 3. Filter by Tier = Major (with Top N restored) shows unplayed cell cleanly
    at.slider(key="matchup_top_n").set_value(10).run()
    at.selectbox(key="matchup_tier").select("Major").run()
    assert not at.exception
    major_trace = _plotly_specs(at)[0]["data"][0]
    assert major_trace["x"][0] == "Darkrai ex"
    pika_idx = major_trace["y"].index("Pikachu ex")
    mew_idx = major_trace["x"].index("Mewtwo ex")
    assert major_trace["z"][pika_idx][mew_idx] is None
    assert "0 場" in major_trace["hovertext"][pika_idx][mew_idx]

    # 4. Empty Format Era C1 renders graceful empty state
    at.selectbox(key="matchup_tier").select("all").run()
    at.selectbox(key="matchup_era").select("C1").run()
    assert not at.exception
    assert len(_plotly_specs(at)) == 0
    assert len(at.info) >= 1
    assert "查無符合條件" in str(at.info[0].value)


def test_matchup_matrix_handles_missing_duckdb_and_missing_tables_gracefully(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at.run()
    at.switch_page("pages/matchup_matrix.py").run()
    assert not at.exception
    assert len(at.error) >= 1

    # Card-only DuckDB missing mart_matchups renders st.error cleanly
    card_only_db = tmp_path / "card_only.duckdb"
    with duckdb.connect(str(card_only_db)) as con:
        con.execute("CREATE TABLE dim_card (card_id VARCHAR)")
        con.execute("CREATE TABLE dim_card_print (print_id VARCHAR)")
    monkeypatch.setenv("PTCG_DUCKDB_PATH", str(card_only_db))
    at_missing = AppTest.from_file(str(APP_MAIN), default_timeout=15)
    at_missing.run()
    at_missing.switch_page("pages/matchup_matrix.py").run()
    assert not at_missing.exception
    assert len(at_missing.error) >= 1
