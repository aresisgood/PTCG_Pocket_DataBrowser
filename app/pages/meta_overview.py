"""Meta Overview page: Meta four-quadrant scatter plot and weekly trend lines."""

from __future__ import annotations

from statistics import median
from typing import Literal

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    MatchPhaseFilter,
    MetaArchetypeStats,
    MetaOverview,
    MetaQuery,
    MetaTrends,
    ReleaseArtifactError,
    TournamentTierFilter,
)
from app.runtime import load_engine

TrendMetric = Literal["meta_share", "non_mirror_win_rate"]

_ALL_ERAS_OPTION = "__all__"

_TIER_LABELS: dict[TournamentTierFilter, str] = {
    "all": "全部合格賽事（≥50 人）",
    "Standard": "Standard（50–127 人）",
    "Major": "Major（≥128 人）",
}

_WINDOW_LABELS: dict[int | None, str] = {
    None: "整個 Format Era",
    7: "近 7 天",
    14: "近 14 天",
    30: "近 30 天",
}

_PHASE_LABELS: dict[MatchPhaseFilter, str] = {
    "all": "全部階段（Swiss + Top Cut）",
    "swiss": "Swiss 瑞士制",
    "top_cut": "Top Cut 淘汰賽",
}

_TREND_METRIC_LABELS: dict[TrendMetric, str] = {
    "meta_share": "環境佔比 (%)",
    "non_mirror_win_rate": "Non-Mirror Win Rate (%)",
}


def _pct(value: float | None) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _bubble_sizes(items: list[MetaArchetypeStats]) -> list[float]:
    if not items:
        return []
    weights = [max(item.total_matches, item.entries, 1) for item in items]
    max_weight = max(weights)
    return [14.0 + 28.0 * (w / max_weight) ** 0.5 for w in weights]


def _build_quadrant_figure(overview: MetaOverview) -> go.Figure | None:
    plotted = [a for a in overview.archetypes if a.non_mirror_win_rate is not None]
    if not plotted:
        return None

    shares_pct = [round(a.meta_share * 100, 2) for a in plotted]
    win_rates_pct = [round((a.non_mirror_win_rate or 0.0) * 100, 2) for a in plotted]
    names = [a.archetype_name for a in plotted]
    sizes = _bubble_sizes(plotted)
    hover_data = [
        [
            _pct(a.draw_rate),
            a.non_mirror_wins,
            a.non_mirror_losses,
            a.total_matches,
            a.entries,
            _pct(a.top_cut_rate),
        ]
        for a in plotted
    ]

    median_share = median(shares_pct)
    fig = go.Figure(
        data=[
            go.Scatter(
                x=shares_pct,
                y=win_rates_pct,
                text=names,
                customdata=hover_data,
                mode="markers+text",
                textposition="top center",
                marker={
                    "size": sizes,
                    "color": win_rates_pct,
                    "colorscale": "RdYlGn",
                    "cmin": 40,
                    "cmax": 60,
                    "showscale": True,
                    "colorbar": {"title": "勝率 (%)"},
                    "line": {"width": 1, "color": "rgba(255,255,255,0.6)"},
                },
                hovertemplate=(
                    "<b>%{text}</b><br>"
                    "環境佔比：%{x:.1f}%<br>"
                    "Non-Mirror Win Rate：%{y:.1f}%<br>"
                    "Draw Rate：%{customdata[0]}<br>"
                    "非鏡像戰績：%{customdata[1]} 勝 %{customdata[2]} 敗<br>"
                    "有效對局數：%{customdata[3]} ｜ 參賽人次：%{customdata[4]}<br>"
                    "Top Cut 轉換率：%{customdata[5]}"
                    "<extra></extra>"
                ),
            )
        ]
    )

    fig.add_hline(y=50, line_dash="dash", line_color="gray", annotation_text="50% 勝率線")
    fig.add_vline(
        x=median_share,
        line_dash="dot",
        line_color="gray",
        annotation_text=f"中位佔比 ({median_share:.1f}%)",
    )
    fig.update_layout(
        title="Meta 四象限分佈（環境佔比 vs. Non-Mirror Win Rate）",
        xaxis_title="環境佔比 (%)",
        yaxis_title="Non-Mirror Win Rate (%)",
        height=480,
        margin={"l": 40, "r": 20, "t": 55, "b": 40},
    )
    return fig


def _build_trend_figure(trends: MetaTrends, metric: TrendMetric) -> go.Figure | None:
    if not trends.points or not trends.archetype_ids or not trends.weeks:
        return None

    ordered_week_labels = [week.strftime("%Y/%m/%d") for week in trends.weeks]
    points_by_arch_week: dict[str, dict[str, tuple[float | None, str, int, int]]] = {}
    name_by_arch: dict[str, str] = {}
    for point in trends.points:
        name_by_arch[point.archetype_id] = point.archetype_name
        week_label = point.tournament_week.strftime("%Y/%m/%d")
        raw_value = (
            point.meta_share * 100
            if metric == "meta_share"
            else (
                point.non_mirror_win_rate * 100
                if point.non_mirror_win_rate is not None
                else None
            )
        )
        points_by_arch_week.setdefault(point.archetype_id, {})[week_label] = (
            round(raw_value, 2) if raw_value is not None else None,
            _pct(point.draw_rate),
            point.total_matches,
            point.entries,
        )

    fig = go.Figure()
    for arch_id in trends.archetype_ids:
        week_map = points_by_arch_week.get(arch_id)
        if not week_map:
            continue
        arch_name = name_by_arch.get(arch_id, arch_id)
        y_values: list[float | None] = []
        customdata: list[list[str | int]] = []
        for week_label in ordered_week_labels:
            entry = week_map.get(week_label)
            if entry is None:
                y_values.append(None)
                customdata.append(["—", 0, 0])
            else:
                y_values.append(entry[0])
                customdata.append([entry[1], entry[2], entry[3]])
        fig.add_trace(
            go.Scatter(
                x=ordered_week_labels,
                y=y_values,
                name=arch_name,
                mode="lines+markers",
                connectgaps=False,
                customdata=customdata,
                hovertemplate=(
                    f"<b>{arch_name}</b><br>"
                    "週次：%{x}<br>"
                    f"{_TREND_METRIC_LABELS[metric]}：%{{y:.1f}}%<br>"
                    "Draw Rate：%{customdata[0]}<br>"
                    "有效對局數：%{customdata[1]} ｜ 參賽人次：%{customdata[2]}"
                    "<extra></extra>"
                ),
            )
        )

    if not fig.data:
        return None

    if metric == "non_mirror_win_rate":
        fig.add_hline(y=50, line_dash="dash", line_color="gray")

    fig.update_layout(
        title=f"主流 Archetype 週次趨勢（{_TREND_METRIC_LABELS[metric]}）",
        xaxis={
            "title": "週次（週一起算）",
            "type": "category",
            "categoryorder": "array",
            "categoryarray": ordered_week_labels,
        },
        yaxis_title=_TREND_METRIC_LABELS[metric],
        height=420,
        margin={"l": 40, "r": 20, "t": 55, "b": 40},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
    )
    return fig


def _build_summary_table(overview: MetaOverview) -> pd.DataFrame:
    rows = [
        {
            "Archetype": item.archetype_name,
            "參賽人次": item.entries,
            "環境佔比": _pct(item.meta_share),
            "Non-Mirror Win Rate": _pct(item.non_mirror_win_rate),
            "Draw Rate": _pct(item.draw_rate),
            "非鏡像勝負": f"{item.non_mirror_wins}-{item.non_mirror_losses}",
            "有效場數": item.total_matches,
            "Top Cut 轉換率": _pct(item.top_cut_rate),
        }
        for item in overview.archetypes
    ]
    return pd.DataFrame(rows)


def render_meta_overview(engine: AnalysisEngine) -> None:
    """Render the Meta Overview page backed directly by Gold DuckDB via AnalysisEngine."""
    st.title("環境總覽")
    st.caption(
        "聚焦 Eligible Tournament（標準賽制 ≥50 人），"
        "以 Non-Mirror Win Rate（排除 Mirror Match 與平手）"
        "與獨立 Draw Rate 檢視競技 Meta 結構與週次演變。"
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

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        selected_era_raw = st.selectbox(
            "Format Era",
            options=era_ids,
            index=default_era_index,
            format_func=lambda v: era_labels[v],
            key="meta_era",
        )
    with col2:
        selected_tier: TournamentTierFilter = st.selectbox(
            "賽事規模層級",
            options=list(options.tiers),
            format_func=lambda v: _TIER_LABELS[v],
            key="meta_tier",
        )
    with col3:
        selected_window: int | None = st.selectbox(
            "滾動時間窗",
            options=list(options.windows),
            format_func=lambda v: _WINDOW_LABELS[v],
            key="meta_window",
        )
    with col4:
        selected_phase: MatchPhaseFilter = st.selectbox(
            "賽程階段",
            options=list(options.phases),
            format_func=lambda v: _PHASE_LABELS[v],
            key="meta_phase",
        )

    era_id = None if selected_era_raw == _ALL_ERAS_OPTION else selected_era_raw
    query = MetaQuery(
        format_era_id=era_id,
        tournament_tier=selected_tier,
        window_days=selected_window,
        phase=selected_phase,
    )

    overview = engine.meta_overview(query)
    trends = engine.meta_trends(query)

    if overview.eligible_tournaments == 0 or not overview.archetypes:
        st.info(
            "查無符合條件的 Eligible Tournament 賽事資料，"
            "請放寬 Format Era、賽事規模層級、滾動時間窗或賽程階段篩選。"
        )
        return

    date_span = (
        f"{overview.date_start.strftime('%Y/%m/%d')} – {overview.date_end.strftime('%Y/%m/%d')}"
        if overview.date_start is not None and overview.date_end is not None
        else "—"
    )
    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric("合格賽事場數", f"{overview.eligible_tournaments:,}")
    kpi2.metric("參賽人次", f"{overview.total_entries:,}")
    kpi3.metric("有效對局數", f"{overview.total_matches:,}")
    kpi4.metric("涵蓋期間", date_span)

    quadrant_fig = _build_quadrant_figure(overview)
    if quadrant_fig is not None:
        st.plotly_chart(quadrant_fig, width="stretch")
    else:
        st.info("目前篩選區間內缺少具非鏡像勝負對局的 Archetype，暫無法繪製 Meta 四象限圖。")

    st.divider()
    trend_metric: TrendMetric = st.selectbox(
        "週次趨勢指標",
        options=["meta_share", "non_mirror_win_rate"],
        format_func=lambda v: _TREND_METRIC_LABELS[v],
        key="meta_trend_metric",
    )
    trend_fig = _build_trend_figure(trends, trend_metric)
    if trend_fig is not None:
        st.plotly_chart(trend_fig, width="stretch")
    else:
        st.info("目前篩選區間內無足夠週次資料可繪製趨勢折線圖。")

    st.subheader("Archetype 環境表現明細")
    st.dataframe(_build_summary_table(overview), width="stretch", hide_index=True)


def meta_overview_page() -> None:
    """Page entrypoint for Streamlit navigation."""
    try:
        engine = load_engine()
        render_meta_overview(engine)
    except (AnalysisArtifactError, ReleaseArtifactError) as exc:
        st.error(f"無法載入 Gold DuckDB 環境資料：{exc}")


if __name__ == "__main__":
    meta_overview_page()
