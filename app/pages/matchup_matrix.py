"""Matchup Matrix page: interactive calibrated Archetype heatmap with Wilson 95% CI."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    MatchupMatrix,
    MatchupMatrixCell,
    MatchupMatrixQuery,
    ReleaseArtifactError,
    TournamentTierFilter,
)
from app.runtime import load_engine

_ALL_ERAS_OPTION = "__all__"

_TIER_LABELS: dict[TournamentTierFilter, str] = {
    "all": "全部合格賽事（≥50 人）",
    "Standard": "Standard（50–127 人）",
    "Major": "Major（≥128 人）",
}


def _pct(value: float | None) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _format_cell_text(cell: MatchupMatrixCell) -> str:
    if cell.is_mirror:
        return f"50.0%<br>(Mirror {cell.mirror_matches})"
    if cell.calibrated_win_rate is None or cell.total_matches == 0:
        return "—"
    return f"{cell.calibrated_win_rate * 100:.1f}%<br>(n={cell.total_matches})"


def _format_cell_hover(cell: MatchupMatrixCell) -> str:
    if cell.is_mirror:
        return (
            f"<b>{cell.archetype_name}（Mirror Match）</b><br>"
            "對角線固定勝率：50.0%<br>"
            "95% 信賴區間：[50.0%, 50.0%]<br>"
            f"Mirror Match 場數：{cell.mirror_matches} 場（平手 {cell.draws} 場）"
        )
    if cell.total_matches == 0 or cell.calibrated_win_rate is None:
        return (
            f"<b>{cell.archetype_name} vs. {cell.opponent_archetype_name}</b><br>"
            "原始場數：0 場（尚無對戰樣本）"
        )
    ci_text = (
        f"[{_pct(cell.ci_lower)}, {_pct(cell.ci_upper)}]"
        if cell.ci_lower is not None and cell.ci_upper is not None
        else "—"
    )
    return (
        f"<b>{cell.archetype_name} vs. {cell.opponent_archetype_name}</b><br>"
        f"校準勝率 (Empirical Bayes)：{_pct(cell.calibrated_win_rate)}<br>"
        f"95% 信賴區間 (Wilson)：{ci_text}<br>"
        f"原始勝率：{_pct(cell.raw_win_rate)}<br>"
        f"原始場數：{cell.total_matches} 場"
        f"（{cell.wins} 勝 {cell.losses} 敗 {cell.draws} 平）<br>"
        f"Draw Rate：{_pct(cell.draw_rate)}"
    )


def _build_heatmap_figure(matrix: MatchupMatrix) -> go.Figure | None:
    if not matrix.archetypes or not matrix.cells:
        return None

    labels = [arch.archetype_name for arch in matrix.archetypes]
    z_values: list[list[float | None]] = []
    text_values: list[list[str]] = []
    hover_values: list[list[str]] = []

    for row in matrix.cells:
        z_row: list[float | None] = []
        text_row: list[str] = []
        hover_row: list[str] = []
        for cell in row:
            z_row.append(
                round(cell.calibrated_win_rate * 100, 1)
                if cell.calibrated_win_rate is not None
                else None
            )
            text_row.append(_format_cell_text(cell))
            hover_row.append(_format_cell_hover(cell))
        z_values.append(z_row)
        text_values.append(text_row)
        hover_values.append(hover_row)

    fig = go.Figure(
        data=[
            go.Heatmap(
                z=z_values,
                x=labels,
                y=labels,
                text=text_values,
                texttemplate="%{text}",
                hovertext=hover_values,
                hovertemplate="%{hovertext}<extra></extra>",
                colorscale="RdYlGn",
                zmin=30,
                zmax=70,
                zmid=50,
                xgap=2,
                ygap=2,
                colorbar={"title": "校準勝率 (%)"},
            )
        ]
    )
    height = max(420, 180 + 48 * len(labels))
    fig.update_layout(
        title="主流 Archetype 校準對戰熱力圖（列為我方，欄為對手）",
        xaxis={"title": "對手 Archetype", "side": "top", "tickangle": -25},
        yaxis={"title": "我方 Archetype", "autorange": "reversed"},
        height=height,
        margin={"l": 40, "r": 20, "t": 110, "b": 40},
    )
    return fig


def _build_detail_table(matrix: MatchupMatrix) -> pd.DataFrame:
    non_mirror_cells = [
        cell
        for row in matrix.cells
        for cell in row
        if not cell.is_mirror and cell.total_matches > 0
    ]
    non_mirror_cells.sort(
        key=lambda cell: (-cell.total_matches, cell.archetype_name, cell.opponent_archetype_name)
    )
    rows = [
        {
            "我方 Archetype": cell.archetype_name,
            "對手 Archetype": cell.opponent_archetype_name,
            "校準勝率": _pct(cell.calibrated_win_rate),
            "95% 信賴區間": (
                f"[{_pct(cell.ci_lower)}, {_pct(cell.ci_upper)}]"
                if cell.ci_lower is not None and cell.ci_upper is not None
                else "—"
            ),
            "原始勝率": _pct(cell.raw_win_rate),
            "勝-敗-平": f"{cell.wins}-{cell.losses}-{cell.draws}",
            "原始場數": cell.total_matches,
            "Draw Rate": _pct(cell.draw_rate),
        }
        for cell in non_mirror_cells
    ]
    return pd.DataFrame(rows)


def render_matchup_matrix(engine: AnalysisEngine) -> None:
    """Render the Matchup Matrix page backed directly by Gold DuckDB via AnalysisEngine."""
    st.title("對戰矩陣")
    st.caption(
        "聚焦 Eligible Tournament（標準賽制 ≥50 人），以 Empirical Bayes（Beta-Binomial 平滑）"
        "與 Wilson 95% 信賴區間呈現 Top N 主流 Archetype 雙向對戰關係；"
        "對角線固定標記為 Mirror Match 50% 與 Mirror Match 場數。"
    )

    options = engine.meta_filter_options()
    era_labels: dict[str, str] = {_ALL_ERAS_OPTION: "全部 Format Era"}
    era_ids: list[str] = [_ALL_ERAS_OPTION]
    for era in options.eras:
        era_ids.append(era.format_era_id)
        era_labels[era.format_era_id] = (
            f"{era.format_era_id} — {era.era_name}（{era.eligible_tournaments} 場）"
        )

    default_era_value = (
        options.default_format_era_id
        if options.default_format_era_id in era_labels
        else _ALL_ERAS_OPTION
    )
    default_era_index = era_ids.index(default_era_value)

    col1, col2, col3 = st.columns(3)
    with col1:
        selected_era_raw = st.selectbox(
            "Format Era",
            options=era_ids,
            index=default_era_index,
            format_func=lambda v: era_labels[v],
            key="matchup_era",
        )
    with col2:
        selected_tier: TournamentTierFilter = st.selectbox(
            "賽事規模層級",
            options=list(options.tiers),
            format_func=lambda v: _TIER_LABELS[v],
            key="matchup_tier",
        )
    with col3:
        selected_top_n = int(
            st.slider(
                "Top N 主流 Archetype",
                min_value=2,
                max_value=20,
                value=10,
                step=1,
                key="matchup_top_n",
            )
        )

    era_id = None if selected_era_raw == _ALL_ERAS_OPTION else selected_era_raw
    query = MatchupMatrixQuery(
        format_era_id=era_id,
        tournament_tier=selected_tier,
        top_n=selected_top_n,
    )
    matrix = engine.matchup_matrix(query)

    if matrix.eligible_tournaments == 0 or not matrix.archetypes:
        st.info(
            "查無符合條件的 Eligible Tournament 對戰資料，"
            "請放寬 Format Era 或賽事規模層級篩選。"
        )
        return

    prior_half = matrix.prior_strength / 2.0
    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric("合格賽事場數", f"{matrix.eligible_tournaments:,}")
    kpi2.metric("納入主流 Archetype", f"{len(matrix.archetypes)}")
    kpi3.metric("矩陣有效對局數", f"{matrix.total_matches:,}")
    kpi4.metric("Empirical Bayes 先驗", f"Beta({prior_half:g}, {prior_half:g})")

    heatmap_fig = _build_heatmap_figure(matrix)
    if heatmap_fig is not None:
        st.plotly_chart(heatmap_fig, width="stretch")

    detail_df = _build_detail_table(matrix)
    if not detail_df.empty:
        st.subheader("非鏡像對戰校準明細")
        st.dataframe(detail_df, width="stretch", hide_index=True)


def matchup_matrix_page() -> None:
    """Page entrypoint for Streamlit navigation."""
    try:
        engine = load_engine()
        render_matchup_matrix(engine)
    except (AnalysisArtifactError, ReleaseArtifactError) as exc:
        st.error(f"無法載入 Gold DuckDB 對戰矩陣資料：{exc}")


if __name__ == "__main__":
    matchup_matrix_page()
