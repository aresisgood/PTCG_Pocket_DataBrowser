"""Archetype Deep-Dive page: Consensus Decklist and Tech Card Win-Rate Lift."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    ArchetypeDetail,
    ArchetypeDetailQuery,
    CardLiftRecord,
    CardRole,
    ConsensusCard,
    ReleaseArtifactError,
)
from app.runtime import load_engine

LiftMetric = Literal["win_rate_lift", "top_cut_rate_lift"]

_MIN_ENTRY_OPTIONS = (1, 2, 3, 5, 10, 20)
_MIN_MATCH_OPTIONS = (0, 1, 5, 10, 20, 50)

_ROLE_LABELS: dict[CardRole, str] = {
    "core": "核心 (≥80%)",
    "flex": "彈性 (25–80%)",
    "tech": "對策 (<25%)",
}

_ROLE_COLORS: dict[CardRole, str] = {
    "core": "#2563eb",
    "flex": "#0ea5e9",
    "tech": "#94a3b8",
}

_LIFT_METRIC_LABELS: dict[LiftMetric, str] = {
    "win_rate_lift": "Non-Mirror Win Rate Lift (%pt)",
    "top_cut_rate_lift": "Top Cut 機率 Lift (%pt)",
}


@dataclass(frozen=True, slots=True)
class _LiftPoint:
    record: CardLiftRecord
    lift: float
    ci_lower: float
    ci_upper: float
    is_significant: bool
    with_rate: float | None
    without_rate: float | None
    with_sample: int
    without_sample: int


def _pct(value: float | None) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _pp(value: float | None) -> str:
    return f"{value * 100:+.1f}%pt" if value is not None else "—"


def _ci_text(
    lift: float | None,
    lower: float | None,
    upper: float | None,
) -> str:
    if lift is None or lower is None or upper is None:
        return "—"
    return f"{lift * 100:+.1f}%pt [{lower * 100:+.1f}, {upper * 100:+.1f}]"


def _significance_label(lift: float | None, is_significant: bool) -> str:
    if lift is None:
        return "樣本不足"
    if not is_significant:
        return "未達顯著（含 0）"
    return "顯著正向" if lift > 0 else "顯著負向"


def _significance_color(lift: float, is_significant: bool) -> str:
    if not is_significant:
        return "#64748b"
    return "#16a34a" if lift > 0 else "#dc2626"


def _extract_lift_point(
    item: CardLiftRecord,
    metric: LiftMetric,
    *,
    min_top_cut_entries: int,
) -> _LiftPoint | None:
    if metric == "win_rate_lift":
        if (
            item.win_rate_lift is None
            or item.win_rate_lift_ci_lower is None
            or item.win_rate_lift_ci_upper is None
        ):
            return None
        return _LiftPoint(
            record=item,
            lift=item.win_rate_lift,
            ci_lower=item.win_rate_lift_ci_lower,
            ci_upper=item.win_rate_lift_ci_upper,
            is_significant=item.is_win_rate_lift_significant,
            with_rate=item.with_non_mirror_win_rate,
            without_rate=item.without_non_mirror_win_rate,
            with_sample=item.with_non_mirror_decisive_matches,
            without_sample=item.without_non_mirror_decisive_matches,
        )

    if (
        item.top_cut_rate_lift is None
        or item.top_cut_lift_ci_lower is None
        or item.top_cut_lift_ci_upper is None
        or item.with_top_cut_field_entries < min_top_cut_entries
        or item.without_top_cut_field_entries < min_top_cut_entries
    ):
        return None
    return _LiftPoint(
        record=item,
        lift=item.top_cut_rate_lift,
        ci_lower=item.top_cut_lift_ci_lower,
        ci_upper=item.top_cut_lift_ci_upper,
        is_significant=item.is_top_cut_lift_significant,
        with_rate=item.with_top_cut_rate,
        without_rate=item.without_top_cut_rate,
        with_sample=item.with_top_cut_field_entries,
        without_sample=item.without_top_cut_field_entries,
    )


def _build_consensus_figure(cards: tuple[ConsensusCard, ...]) -> go.Figure | None:
    if not cards:
        return None

    ordered = list(reversed(cards))
    fig = go.Figure(
        data=[
            go.Bar(
                orientation="h",
                x=[round(card.adoption_rate * 100, 1) for card in ordered],
                y=[card.card_name for card in ordered],
                text=[
                    f"{card.adoption_rate * 100:.0f}% · 平均 {card.avg_copies_when_included:.2f} 張"
                    for card in ordered
                ],
                textposition="outside",
                marker={
                    "color": [_ROLE_COLORS[card.card_role] for card in ordered],
                },
                customdata=[
                    [
                        _ROLE_LABELS[card.card_role],
                        f"{card.avg_copies_when_included:.2f}",
                        f"{card.avg_copies_overall:.2f}",
                        card.entries_with_card,
                        card.archetype_entries,
                        card.canonical_print_id,
                    ]
                    for card in ordered
                ],
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "分類：%{customdata[0]}<br>"
                    "採用率：%{x:.1f}%（%{customdata[3]} / %{customdata[4]} 份牌表）<br>"
                    "投入時平均張數：%{customdata[1]} 張<br>"
                    "全體平均張數：%{customdata[2]} 張<br>"
                    "代表卡面：%{customdata[5]}"
                    "<extra></extra>"
                ),
            )
        ]
    )
    chart_height = max(320, min(900, 120 + len(ordered) * 32))
    fig.update_layout(
        title="Consensus Decklist 採用率分佈（依 Card 粒度歸併異畫）",
        xaxis={"title": "採用率 (%)", "range": [0, 118]},
        yaxis={"title": ""},
        height=chart_height,
        margin={"l": 160, "r": 40, "t": 55, "b": 40},
    )
    return fig


def _build_lift_figure(
    lifts: tuple[CardLiftRecord, ...],
    metric: LiftMetric,
    *,
    min_top_cut_entries: int = 1,
) -> go.Figure | None:
    points = [
        pt
        for item in lifts
        if (
            pt := _extract_lift_point(
                item,
                metric,
                min_top_cut_entries=min_top_cut_entries,
            )
        )
        is not None
    ]
    if not points:
        return None

    points.sort(key=lambda pt: (pt.lift, pt.record.card_name))

    x_vals = [round(pt.lift * 100, 2) for pt in points]
    err_plus = [round((pt.ci_upper - pt.lift) * 100, 2) for pt in points]
    err_minus = [round((pt.lift - pt.ci_lower) * 100, 2) for pt in points]
    y_labels = [pt.record.card_name for pt in points]
    colors = [_significance_color(pt.lift, pt.is_significant) for pt in points]

    customdata = [
        [
            _ci_text(pt.lift, pt.ci_lower, pt.ci_upper),
            _significance_label(pt.lift, pt.is_significant),
            pt.record.with_entries,
            pt.record.without_entries,
            pt.with_sample,
            pt.without_sample,
            _pct(pt.with_rate),
            _pct(pt.without_rate),
            _pp(pt.record.eb_win_rate_lift),
        ]
        for pt in points
    ]

    is_win_rate = metric == "win_rate_lift"
    sample_unit = "決勝場" if is_win_rate else "Top Cut 賽事人次"
    extra_eb_line = "EB 校準 Lift：%{customdata[8]}<br>" if is_win_rate else ""

    fig = go.Figure(
        data=[
            go.Scatter(
                x=x_vals,
                y=y_labels,
                mode="markers",
                marker={"size": 10, "color": colors},
                error_x={
                    "type": "data",
                    "symmetric": False,
                    "array": err_plus,
                    "arrayminus": err_minus,
                    "color": "#94a3b8",
                    "thickness": 2,
                },
                customdata=customdata,
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "Lift (95% CI)：%{customdata[0]}<br>"
                    f"{extra_eb_line}"
                    "統計判定：%{customdata[1]}<br>"
                    "帶卡組：%{customdata[6]}（%{customdata[2]} 人次 / "
                    f"%{{customdata[4]}} {sample_unit}）<br>"
                    "未帶卡組：%{customdata[7]}（%{customdata[3]} 人次 / "
                    f"%{{customdata[5]}} {sample_unit}）"
                    "<extra></extra>"
                ),
            )
        ]
    )
    fig.add_vline(
        x=0,
        line_dash="dash",
        line_color="gray",
        annotation_text="0%pt（無差異基準）",
    )
    chart_height = max(320, min(900, 120 + len(points) * 34))
    fig.update_layout(
        title=f"Tech Card Lift 與 95% 信賴區間（{_LIFT_METRIC_LABELS[metric]}）",
        xaxis_title=_LIFT_METRIC_LABELS[metric],
        yaxis_title="",
        height=chart_height,
        margin={"l": 160, "r": 40, "t": 55, "b": 40},
    )
    return fig


def _build_consensus_table(cards: tuple[ConsensusCard, ...]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Card": card.card_name,
                "角色分類": _ROLE_LABELS[card.card_role],
                "種類": card.card_type,
                "採用率": _pct(card.adoption_rate),
                "投入時平均張數": f"{card.avg_copies_when_included:.2f}",
                "全體平均張數": f"{card.avg_copies_overall:.2f}",
                "投入人次 / 總牌表數": f"{card.entries_with_card} / {card.archetype_entries}",
                "代表卡面": card.canonical_print_id,
            }
            for card in cards
        ]
    )


def _top_cut_group_text(entries: int, field_entries: int, rate: float | None) -> str:
    if field_entries == 0:
        return "—（0 / 0）"
    return f"{_pct(rate)}（{entries} / {field_entries}）"


def _build_lift_table(
    lifts: tuple[CardLiftRecord, ...],
    metric: LiftMetric,
) -> pd.DataFrame:
    ordered = sorted(
        lifts,
        key=lambda item: (
            (
                item.win_rate_lift is None
                if metric == "win_rate_lift"
                else item.top_cut_rate_lift is None
            ),
            -(
                (item.win_rate_lift or 0.0)
                if metric == "win_rate_lift"
                else (item.top_cut_rate_lift or 0.0)
            ),
            item.card_name,
        ),
    )
    return pd.DataFrame(
        [
            {
                "Card": item.card_name,
                "採用率": _pct(item.adoption_rate),
                "帶卡組（人次 / 決勝場）": (
                    f"{item.with_entries} / {item.with_non_mirror_decisive_matches}"
                ),
                "未帶卡組（人次 / 決勝場）": (
                    f"{item.without_entries} / {item.without_non_mirror_decisive_matches}"
                ),
                "帶卡勝率": _pct(item.with_non_mirror_win_rate),
                "未帶卡勝率": _pct(item.without_non_mirror_win_rate),
                "勝率 Lift (95% CI)": _ci_text(
                    item.win_rate_lift,
                    item.win_rate_lift_ci_lower,
                    item.win_rate_lift_ci_upper,
                ),
                "EB 校準 Lift": _pp(item.eb_win_rate_lift),
                "勝率顯著性": _significance_label(
                    item.win_rate_lift,
                    item.is_win_rate_lift_significant,
                ),
                "帶卡 Top Cut": _top_cut_group_text(
                    item.with_top_cut_entries,
                    item.with_top_cut_field_entries,
                    item.with_top_cut_rate,
                ),
                "未帶卡 Top Cut": _top_cut_group_text(
                    item.without_top_cut_entries,
                    item.without_top_cut_field_entries,
                    item.without_top_cut_rate,
                ),
                "Top Cut Lift (95% CI)": _ci_text(
                    item.top_cut_rate_lift,
                    item.top_cut_lift_ci_lower,
                    item.top_cut_lift_ci_upper,
                ),
                "Top Cut 顯著性": _significance_label(
                    item.top_cut_rate_lift,
                    item.is_top_cut_lift_significant,
                ),
            }
            for item in ordered
        ]
    )


def _render_detail_body(
    detail: ArchetypeDetail,
    lift_metric: LiftMetric,
    *,
    min_top_cut_entries: int,
) -> None:
    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric("有效牌表數", f"{detail.decklist_entries:,}")
    kpi2.metric("環境佔比", _pct(detail.meta_share))
    kpi3.metric(
        "Non-Mirror Win Rate",
        _pct(detail.non_mirror_win_rate),
        help=(
            f"非鏡像勝負：{detail.non_mirror_wins} 勝 {detail.non_mirror_losses} 敗"
            f" ｜ Draw Rate：{_pct(detail.draw_rate)}"
        ),
    )
    kpi4.metric("Top Cut 轉換率", _pct(detail.top_cut_rate))

    st.subheader("Consensus Decklist（共識牌表組成）")
    consensus_fig = _build_consensus_figure(detail.consensus_cards)
    if consensus_fig is not None:
        st.plotly_chart(consensus_fig, width="stretch")
    st.dataframe(_build_consensus_table(detail.consensus_cards), width="stretch", hide_index=True)

    st.divider()
    st.subheader("Tech Card Win-Rate Lift 與 Top Cut 提升")
    if detail.excluded_low_sample_lifts > 0:
        st.caption(
            f"已依樣本門檻隱藏 {detail.excluded_low_sample_lifts} 張小樣本卡片；"
            "凡 95% 信賴區間橫跨 0%pt 者均標記為未達顯著（灰色），避免將小樣本雜訊誤判為優勢。"
        )
    else:
        st.caption(
            "誤差線為 Newcombe-Wilson 95% 信賴區間；"
            "凡橫跨 0%pt 者均標記為未達顯著（灰色），並同步呈現 Empirical Bayes 校準 Lift。"
        )

    lift_fig = _build_lift_figure(
        detail.card_lifts,
        lift_metric,
        min_top_cut_entries=min_top_cut_entries,
    )
    if lift_fig is not None:
        st.plotly_chart(lift_fig, width="stretch")
        st.dataframe(
            _build_lift_table(detail.card_lifts, lift_metric),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info(
            "目前樣本門檻或指標下沒有可比較的帶卡／未帶卡對照資料，"
            "請放寬最少人次與場數門檻，或切換其他 Archetype。"
        )


def render_archetype_deep_dive(engine: AnalysisEngine) -> None:
    """Render the Archetype Deep-Dive page backed by Gold DuckDB via AnalysisEngine."""
    st.title("原型深潛")
    st.caption(
        "彙整各 Format Era 全體合格 Tournament Entry 的 Submitted Decklist"
        "（異畫 Card Print 已歸併至 Card），"
        "檢視 Consensus Decklist 組成與 Tech Card Win-Rate / Top Cut Lift。"
    )

    initial_options = engine.archetype_deep_dive_options()
    if not initial_options.eras:
        st.info("目前資料庫中尚無可用的 Format Era 資料。")
        return

    era_ids = [era.format_era_id for era in initial_options.eras]
    era_labels = {
        era.format_era_id: (
            f"{era.format_era_id} — {era.era_name}（{era.eligible_tournaments} 場合格賽事）"
        )
        for era in initial_options.eras
    }
    default_era = (
        initial_options.default_format_era_id
        if initial_options.default_format_era_id in era_labels
        else era_ids[-1]
    )

    top_col1, top_col2 = st.columns(2)
    with top_col1:
        selected_era = st.selectbox(
            "Format Era",
            options=era_ids,
            index=era_ids.index(default_era),
            format_func=lambda v: era_labels[v],
            key="deep_dive_era",
        )

    era_options = engine.archetype_deep_dive_options(format_era_id=selected_era)
    if not era_options.archetypes:
        st.info(f"Format Era `{selected_era}` 目前沒有合格的 Submitted Decklist 資料可供分析。")
        return

    archetype_ids = [arch.archetype_id for arch in era_options.archetypes]
    archetype_labels = {
        arch.archetype_id: f"{arch.archetype_name}（{arch.decklist_entries} 份牌表）"
        for arch in era_options.archetypes
    }
    if st.session_state.get("deep_dive_archetype") not in archetype_labels:
        st.session_state["deep_dive_archetype"] = archetype_ids[0]

    with top_col2:
        selected_archetype = st.selectbox(
            "Archetype",
            options=archetype_ids,
            format_func=lambda v: archetype_labels[v],
            key="deep_dive_archetype",
        )

    ctrl1, ctrl2, ctrl3 = st.columns(3)
    with ctrl1:
        lift_metric: LiftMetric = st.selectbox(
            "Lift 分析指標",
            options=["win_rate_lift", "top_cut_rate_lift"],
            format_func=lambda v: _LIFT_METRIC_LABELS[v],
            key="deep_dive_lift_metric",
        )
    with ctrl2:
        min_group_entries = int(
            st.selectbox(
                "帶卡／未帶卡各組最少參賽人次",
                options=list(_MIN_ENTRY_OPTIONS),
                index=0,
                key="deep_dive_min_entries",
            )
        )
    with ctrl3:
        min_group_matches = int(
            st.selectbox(
                "各組最少非鏡像決勝場數",
                options=list(_MIN_MATCH_OPTIONS),
                index=1,
                key="deep_dive_min_matches",
            )
        )

    detail = engine.archetype_detail(
        ArchetypeDetailQuery(
            archetype_id=selected_archetype,
            format_era_id=selected_era,
            min_group_entries=min_group_entries,
            min_group_matches=min_group_matches,
        )
    )
    if detail is None:
        st.info("查無對應的 Archetype 共識牌表資料。")
        return

    _render_detail_body(
        detail,
        lift_metric,
        min_top_cut_entries=min_group_entries,
    )


def archetype_deep_dive_page() -> None:
    """Page entrypoint for Streamlit navigation."""
    try:
        engine = load_engine()
        render_archetype_deep_dive(engine)
    except (AnalysisArtifactError, ReleaseArtifactError) as exc:
        st.error(f"無法載入 Gold DuckDB 原型深潛資料：{exc}")


if __name__ == "__main__":
    archetype_deep_dive_page()
