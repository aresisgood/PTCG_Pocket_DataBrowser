"""Stateless Deck Diagnosis Room page (ADR-0001, ADR-0004, ADR-0005)."""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlencode

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from analysis import (
    REQUIRED_DECK_SIZE,
    AnalysisArtifactError,
    AnalysisEngine,
    CalibratedMatchupSummary,
    CardPrintRecord,
    CardRecord,
    CardSearchQuery,
    DeckCardInput,
    DeckDiagnosisQuery,
    DeckDiagnosisResult,
    ModelArtifactError,
    ReleaseArtifactError,
    ShapAttribution,
    TimeSplitBenchmarkReport,
    TournamentTierFilter,
    decode_deck_share_param,
    encode_deck_share_param,
    format_decklist_text,
    parse_decklist_text,
)
from app.runtime import load_engine

_PICKER_PAGE_SIZE = 24

_TIER_LABELS: dict[TournamentTierFilter, str] = {
    "all": "全部合格賽事 (≥50 人)",
    "Standard": "Standard (50–127 人)",
    "Major": "Major (≥128 人)",
}

_CONFIDENCE_LABELS: dict[str, str] = {
    "high": "高 (high)",
    "medium": "中 (medium)",
    "low": "低 (low)",
    "unknown": "未知 (unknown)",
}


def _pct(value: float | None) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _format_iso_date_tw(iso_date: str) -> str:
    return iso_date.replace("-", "/")


def _build_shap_figure(
    attributions: tuple[ShapAttribution, ...],
) -> go.Figure | None:
    if not attributions:
        return None
    # Display highest-|SHAP| feature at the top of the horizontal bar chart
    ordered = list(reversed(attributions))
    labels = [item.label for item in ordered]
    values = [round(item.shap_value, 4) for item in ordered]
    colors = ["#16a34a" if item.shap_value >= 0 else "#dc2626" for item in ordered]
    directions = ["正向推升勝率" if item.shap_value >= 0 else "負向拉低勝率" for item in ordered]
    customdata = [[f"{item.shap_value:+.4f}", direction] for item, direction in zip(
        ordered, directions, strict=True
    )]

    fig = go.Figure(
        data=[
            go.Bar(
                x=values,
                y=labels,
                orientation="h",
                marker={"color": colors},
                customdata=customdata,
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    "SHAP Log-odds 貢獻：%{customdata[0]}<br>"
                    "影響方向：%{customdata[1]}"
                    "<extra></extra>"
                ),
            )
        ]
    )
    fig.add_vline(x=0, line_dash="dash", line_color="#64748b", annotation_text="50% 基準")
    fig.update_layout(
        title="Top SHAP 正負向特徵歸因（對稱 LightGBM，對數勝算貢獻）",
        xaxis={"title": "SHAP 貢獻值（正值 = 推升勝率，負值 = 拉低勝率）"},
        yaxis={"title": ""},
        height=max(280, min(620, 120 + len(ordered) * 34)),
        margin={"l": 190, "r": 40, "t": 55, "b": 40},
    )
    return fig


def _build_benchmark_table(report: TimeSplitBenchmarkReport) -> pd.DataFrame:
    rows = [
        ("未平滑查表", report.raw_lookup),
        (f"Empirical Bayes 查表 (prior={report.prior_strength:.1f})", report.empirical_bayes),
        ("線性基準（Logistic Regression）", report.linear_baseline),
        ("對稱 LightGBM（本模型）", report.lightgbm),
    ]
    return pd.DataFrame(
        [
            {
                "方法": name,
                "AUC": f"{m.auc:.4f}" if m.auc is not None else "—",
                "Log-loss": f"{m.log_loss:.4f}",
                "Brier Score": f"{m.brier_score:.4f}",
                "準確率": _pct(m.accuracy),
            }
            for name, m in rows
        ]
    )


def _ci_text(rate: float, lower: float, upper: float) -> str:
    return f"{rate * 100:.1f}% [{lower * 100:.1f}%, {upper * 100:.1f}%]"


def _format_card_option(card: CardRecord) -> str:
    parts = [card.canonical_print_id, card.card_type]
    if card.element:
        parts.append(card.element)
    if card.stage:
        parts.append(card.stage)
    return f"{card.card_name}（{' · '.join(parts)}）"


def _format_print_option(card_print: CardPrintRecord) -> str:
    parts = [card_print.print_id]
    if card_print.set_name:
        parts.append(card_print.set_name)
    if card_print.rarity:
        parts.append(card_print.rarity)
    if card_print.is_canonical_print:
        parts.append("代表卡面")
    return " · ".join(parts)


def _deck_entries_from_state() -> list[DeckCardInput]:
    raw_items = st.session_state.get("diag_deck_cards", [])
    return [item for item in raw_items if isinstance(item, DeckCardInput)]


def _sync_deck_query_param(entries: Sequence[DeckCardInput]) -> str:
    encoded = encode_deck_share_param(entries)
    st.session_state["diag_loaded_query_deck"] = encoded
    if encoded:
        st.query_params["deck"] = encoded
    elif "deck" in st.query_params:
        del st.query_params["deck"]
    return encoded


def _set_deck_entries(entries: Sequence[DeckCardInput], *, sync_query: bool = True) -> None:
    merged: dict[str, int] = {}
    for entry in entries:
        key = entry.identifier.strip()
        merged[key] = merged.get(key, 0) + entry.count
    normalized = [DeckCardInput(k, v) for k, v in merged.items()]
    st.session_state["diag_deck_cards"] = normalized
    if sync_query:
        _sync_deck_query_param(normalized)


def _init_stateless_deck_from_query_params(
    valid_era_ids: list[str],
    valid_tiers: tuple[TournamentTierFilter, ...],
) -> None:
    raw_deck = st.query_params.get("deck")
    if isinstance(raw_deck, str) and raw_deck.strip():
        if st.session_state.get("diag_loaded_query_deck") != raw_deck:
            decoded = decode_deck_share_param(raw_deck)
            if decoded:
                _set_deck_entries(decoded, sync_query=False)
                st.session_state["diag_loaded_query_deck"] = raw_deck
    elif "diag_deck_cards" not in st.session_state:
        st.session_state["diag_deck_cards"] = []

    raw_era = st.query_params.get("era")
    if (
        isinstance(raw_era, str)
        and raw_era in valid_era_ids
        and "diag_era" not in st.session_state
    ):
        st.session_state["diag_era"] = raw_era

    raw_tier = st.query_params.get("tier")
    if (
        isinstance(raw_tier, str)
        and raw_tier in valid_tiers
        and "diag_tier" not in st.session_state
    ):
        st.session_state["diag_tier"] = raw_tier


def _build_matchups_figure(
    best_matchups: tuple[CalibratedMatchupSummary, ...],
    worst_matchups: tuple[CalibratedMatchupSummary, ...],
) -> go.Figure | None:
    combined_by_id: dict[str, CalibratedMatchupSummary] = {}
    for row in (*best_matchups, *worst_matchups):
        combined_by_id[row.opponent_archetype_id] = row
    if not combined_by_id:
        return None

    ordered = sorted(
        combined_by_id.values(),
        key=lambda row: (row.calibrated_win_rate, row.opponent_archetype_name),
    )
    x_vals = [round(row.calibrated_win_rate * 100, 2) for row in ordered]
    err_plus = [round((row.ci_upper - row.calibrated_win_rate) * 100, 2) for row in ordered]
    err_minus = [round((row.calibrated_win_rate - row.ci_lower) * 100, 2) for row in ordered]
    y_labels = [row.opponent_archetype_name for row in ordered]
    colors = [
        "#16a34a" if row.calibrated_win_rate >= 0.52 else (
            "#dc2626" if row.calibrated_win_rate <= 0.48 else "#64748b"
        )
        for row in ordered
    ]
    customdata = [
        [
            _ci_text(row.calibrated_win_rate, row.ci_lower, row.ci_upper),
            f"{row.wins}W-{row.losses}L-{row.draws}D",
            _pct(row.draw_rate),
            _pct(row.opponent_meta_share),
        ]
        for row in ordered
    ]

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
                    "<b>vs %{y}</b><br>"
                    "EB 校準勝率 (95% CI)：%{customdata[0]}<br>"
                    "原始戰績：%{customdata[1]}<br>"
                    "Draw Rate：%{customdata[2]}<br>"
                    "對手環境佔比：%{customdata[3]}"
                    "<extra></extra>"
                ),
            )
        ]
    )
    fig.add_vline(
        x=50,
        line_dash="dash",
        line_color="gray",
        annotation_text="50% 均勢基準",
    )
    fig.update_layout(
        title="主要對局 Empirical Bayes 校準勝率與 Wilson 95% 信賴區間",
        xaxis={"title": "EB 校準勝率 (%)", "range": [0, 100]},
        yaxis={"title": ""},
        height=max(280, min(680, 120 + len(ordered) * 38)),
        margin={"l": 150, "r": 40, "t": 55, "b": 40},
    )
    return fig


def _build_matchup_table(rows: tuple[CalibratedMatchupSummary, ...]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "對手 Archetype": row.opponent_archetype_name,
                "EB 校準勝率 (95% CI)": _ci_text(
                    row.calibrated_win_rate,
                    row.ci_lower,
                    row.ci_upper,
                ),
                "實測 Non-Mirror Win Rate": _pct(row.observed_non_mirror_win_rate),
                "戰績 (W-L-D)": f"{row.wins}-{row.losses}-{row.draws}",
                "Draw Rate": _pct(row.draw_rate),
                "對手 Meta 佔比": _pct(row.opponent_meta_share),
            }
            for row in rows
        ]
    )


def _render_diagnosis_result(result: DeckDiagnosisResult) -> None:
    st.subheader("1. PTCG Pocket 構築規則檢查")
    if result.validation.is_valid:
        st.success(
            f"通過 PTCG Pocket 構築規則驗證（共 {result.validation.total_cards} 張、"
            f"含 {result.validation.basic_pokemon_count} 張 Basic 寶可夢、"
            "同名卡均 ≤ 2 張且全數存在於卡庫）。"
        )
    else:
        violation_lines = [f"- {v.message}" for v in result.validation.violations]
        st.error("構築規則驗證未通過：\n" + "\n".join(violation_lines))

    if result.normalized_cards:
        with st.expander(
            f"檢視異畫正規化後的 Card 清單（共 {len(result.normalized_cards)} 種 Card / "
            f"{result.validation.known_cards} 張）",
            expanded=False,
        ):
            norm_df = pd.DataFrame(
                [
                    {
                        "Card Name": card.card_name,
                        "種類": card.card_type,
                        "階段": card.stage or "—",
                        "Basic": "是" if card.is_basic_pokemon else "否",
                        "張數": card.count,
                        "代表 Card Print": card.canonical_print_id,
                        "輸入卡面": ", ".join(card.source_identifiers),
                    }
                    for card in result.normalized_cards
                ]
            )
            st.dataframe(norm_df, width="stretch", hide_index=True)

    st.divider()
    st.subheader("2. 加權原型分類與 Empirical Bayes 校準環境勝率")

    kpi1, kpi2, kpi3, kpi4 = st.columns(4)
    kpi1.metric(
        "辨識 Archetype",
        result.archetype_name or "未辨識",
        help=f"Consensus Decklist 採用率加權相似度：{result.similarity * 100:.1f}%",
    )
    kpi2.metric(
        "EB 校準環境勝率",
        _pct(result.calibrated_win_rate),
        help=f"Beta-Binomial 先驗強度 = {result.prior_strength:.1f}（已排除 Mirror Match）",
    )
    kpi3.metric(
        "Meta 涵蓋率",
        _pct(result.meta_coverage) if result.supporting_matches > 0 else "—",
        help=f"支撐非鏡像決勝對局：{result.supporting_matches:,} 場",
    )
    kpi4.metric("信心分級", _CONFIDENCE_LABELS.get(result.confidence, result.confidence))

    if result.message:
        if result.calibrated_win_rate is None:
            st.warning(result.message)
        else:
            st.info(result.message)

    if result.best_matchups or result.worst_matchups:
        fig = _build_matchups_figure(result.best_matchups, result.worst_matchups)
        if fig is not None:
            st.plotly_chart(fig, width="stretch")

        best_col, worst_col = st.columns(2)
        with best_col:
            st.markdown("**最有利對局（EB 校準勝率由高至低）**")
            st.dataframe(
                _build_matchup_table(result.best_matchups),
                width="stretch",
                hide_index=True,
            )
        with worst_col:
            st.markdown("**最不利對局（EB 校準勝率由低至高）**")
            st.dataframe(
                _build_matchup_table(result.worst_matchups),
                width="stretch",
                hide_index=True,
            )

    if result.candidates:
        with st.expander("檢視前幾名候選 Archetype 採用率加權相似度", expanded=False):
            cand_df = pd.DataFrame(
                [
                    {
                        "Archetype": cand.archetype_name,
                        "加權相似度": _pct(cand.similarity),
                        "Consensus 牌表樣本數": cand.archetype_entries,
                    }
                    for cand in result.candidates
                ]
            )
            st.dataframe(cand_df, width="stretch", hide_index=True)

    st.divider()
    st.subheader("3. 非線性 ML 模型預估與 SHAP 特徵歸因")
    if result.ml_available and result.ml_win_rate is not None:
        meta = result.ml_model_metadata
        bench = meta.benchmark if meta is not None else None
        ml_col1, ml_col2, ml_col3, ml_col4 = st.columns(4)
        ml_col1.metric(
            "ML 預估環境勝率",
            _pct(result.ml_win_rate),
            help="對稱 LightGBM（0.5 × (P(A, B) + 1 − P(B, A))）依對手 Meta 佔比加權平均",
        )
        ml_col2.metric(
            "ML 評估 Meta 涵蓋率",
            _pct(result.ml_meta_coverage),
            help=f"涵蓋 {result.ml_opponents_evaluated} 個環境對手 Archetype 的 Consensus Decklist",
        )
        ml_col3.metric(
            "時間切分驗證 AUC",
            f"{bench.lightgbm.auc:.3f}" if bench and bench.lightgbm.auc is not None else "—",
            help="以嚴格 Time-based Split 保留未來賽事評估之 ROC AUC",
        )
        ml_col4.metric(
            "驗證 Log-loss / Brier",
            (
                f"{bench.lightgbm.log_loss:.3f} / {bench.lightgbm.brier_score:.3f}"
                if bench is not None
                else "—"
            ),
            help="數值越低代表勝率機率校準越佳",
        )

        if result.ml_message:
            st.info(result.ml_message)

        if meta is not None:
            period = meta.training_period
            st.caption(
                f"模型產物 v{meta.artifact_version}（{meta.model_type}）｜"
                f"訓練期間：{_format_iso_date_tw(period.start_date)} – "
                f"{_format_iso_date_tw(period.end_date)}"
                f"（{period.tournaments:,} 場賽事／{period.matches:,} 場決勝對局、"
                f"{meta.feature_count} 維特徵）"
            )

        shap_fig = _build_shap_figure(result.ml_shap_attributions)
        if shap_fig is not None:
            st.plotly_chart(shap_fig, width="stretch")

        if bench is not None:
            with st.expander("檢視 Time-based Split 四方法離線評估對照報告", expanded=False):
                st.caption(
                    f"訓練期：{_format_iso_date_tw(bench.train_start_date)} – "
                    f"{_format_iso_date_tw(bench.train_end_date)}（{bench.n_train_matches:,} 場）"
                    f" → 測試期：{_format_iso_date_tw(bench.test_start_date)} – "
                    f"{_format_iso_date_tw(bench.test_end_date)}（{bench.n_test_matches:,} 場，"
                    f"查表未見對戰佔比 {bench.unseen_archetype_pair_fraction * 100:.1f}%）"
                )
                st.dataframe(_build_benchmark_table(bench), width="stretch", hide_index=True)
    else:
        st.info(
            result.ml_message
            or "目前尚未載入非線性 ML 對戰模型，已優雅降級為 Empirical Bayes 校準查表診斷。"
        )


def render_deck_diagnosis(engine: AnalysisEngine) -> None:
    """Render the stateless Deck Diagnosis Room backed by Gold DuckDB via AnalysisEngine."""
    st.title("牌組診斷室")
    st.caption(
        "無狀態牌組診斷（ADR-0001）：輸入 20 張 PTCG Pocket 牌組，自動檢查構築規則、"
        "將異畫 Card Print 正規化至 Card 粒度、以 Consensus Decklist 採用率加權分類並回傳 "
        "Empirical Bayes 校準環境勝率。不保存個人帳號或後端資料，支援透過 URL 參數無狀態分享。"
    )

    options = engine.deck_diagnosis_options()
    if not options.eras:
        st.info("目前資料庫中尚無可用的 Format Era 資料。")
        return

    era_ids = [era.format_era_id for era in options.eras]
    era_labels = {
        era.format_era_id: (
            f"{era.format_era_id} — {era.era_name}（{era.eligible_tournaments} 場合格賽事）"
        )
        for era in options.eras
    }
    default_era = (
        options.default_format_era_id
        if options.default_format_era_id in era_labels
        else era_ids[-1]
    )

    _init_stateless_deck_from_query_params(era_ids, options.tiers)

    if st.session_state.get("diag_era") not in era_labels:
        st.session_state["diag_era"] = default_era

    ctrl1, ctrl2, ctrl3 = st.columns([2, 2, 1.5])
    with ctrl1:
        selected_era = st.selectbox(
            "目標 Format Era",
            options=era_ids,
            format_func=lambda v: era_labels[v],
            key="diag_era",
        )
    with ctrl2:
        selected_tier: TournamentTierFilter = st.selectbox(
            "賽事規模層級",
            options=list(options.tiers),
            format_func=lambda v: _TIER_LABELS[v],
            key="diag_tier",
        )
    with ctrl3:
        allow_invalid = st.checkbox(
            "違規時仍試算參考估計",
            value=False,
            key="diag_allow_invalid",
        )

    tab_pick, tab_paste = st.tabs(["挑牌加入", "貼上牌表匯入"])

    with tab_pick:
        picker_query = st.text_input(
            "搜尋卡片（名稱／特性／招式／效果）",
            value="",
            key="diag_picker_query",
        )
        search_page = engine.search_cards(
            CardSearchQuery(query=picker_query, page=1, page_size=_PICKER_PAGE_SIZE)
        )
        if not search_page.items:
            st.info("查無符合關鍵字的 Card。")
        else:
            if search_page.total_count > len(search_page.items):
                st.caption(
                    f"共找到 {search_page.total_count} 張 Card，僅顯示前 "
                    f"{len(search_page.items)} 筆；請輸入更精確關鍵字縮小範圍。"
                )
            cards_by_id = {card.card_id: card for card in search_page.items}
            card_ids = list(cards_by_id.keys())
            if st.session_state.get("diag_picker_card_id") not in cards_by_id:
                st.session_state["diag_picker_card_id"] = card_ids[0]

            pick_col1, pick_col2, pick_col3 = st.columns([3, 3, 1.5])
            with pick_col1:
                chosen_card_id = st.selectbox(
                    "選擇 Card",
                    options=card_ids,
                    format_func=lambda cid: _format_card_option(cards_by_id[cid]),
                    key="diag_picker_card_id",
                )
            detail = engine.get_card_detail(chosen_card_id)
            prints = detail.prints if detail is not None else ()
            prints_by_id = {p.print_id: p for p in prints}
            print_ids = list(prints_by_id.keys())
            if print_ids and st.session_state.get("diag_picker_print_id") not in prints_by_id:
                st.session_state["diag_picker_print_id"] = print_ids[0]

            with pick_col2:
                chosen_print_id = st.selectbox(
                    "選擇 Card Print（含異畫／復刻）",
                    options=print_ids,
                    format_func=lambda pid: _format_print_option(prints_by_id[pid]),
                    key="diag_picker_print_id",
                )
            with pick_col3:
                chosen_count = int(
                    st.selectbox(
                        "張數",
                        options=[1, 2],
                        index=1,
                        key="diag_picker_count",
                    )
                )

            if st.button("加入牌組", key="diag_add_card") and chosen_print_id:
                current = _deck_entries_from_state()
                current.append(DeckCardInput(chosen_print_id, chosen_count))
                _set_deck_entries(current)

    with tab_paste:
        paste_text = st.text_area(
            "貼上牌表（支援 Limitless 格式如 `2 Pikachu ex A1 96` 或精簡格式 `2 A1-96`）",
            height=180,
            key="diag_paste_text",
        )
        if st.button("匯入並取代目前牌組", key="diag_import_button"):
            parsed = parse_decklist_text(paste_text)
            st.session_state["diag_unparsed_lines"] = parsed.unparsed_lines
            _set_deck_entries(parsed.cards)

        unparsed_lines = st.session_state.get("diag_unparsed_lines", ())
        if unparsed_lines:
            st.warning(
                "以下行數無法解析，已略過：\n"
                + "\n".join(f"- `{line}`" for line in unparsed_lines)
            )

    current_entries = _deck_entries_from_state()
    action_col1, action_col2, action_col3 = st.columns([2.5, 2, 1])
    with action_col1:
        if current_entries:
            removable_ids = [entry.identifier for entry in current_entries]
            removable_labels = {
                entry.identifier: f"{entry.identifier}（目前 {entry.count} 張）"
                for entry in current_entries
            }
            if st.session_state.get("diag_remove_card_id") not in removable_labels:
                st.session_state["diag_remove_card_id"] = removable_ids[0]
            remove_id = st.selectbox(
                "移除或調整目前牌組項目",
                options=removable_ids,
                format_func=lambda cid: removable_labels[cid],
                key="diag_remove_card_id",
            )
            if st.button("移除此卡面", key="diag_remove_card_button"):
                remaining = [e for e in current_entries if e.identifier != remove_id]
                _set_deck_entries(remaining)
                current_entries = _deck_entries_from_state()
    with action_col2:
        if st.button("同步無狀態分享連結（URL 參數）", key="diag_sync_share"):
            _sync_deck_query_param(current_entries)
            st.query_params["era"] = selected_era
            st.query_params["tier"] = selected_tier
    with action_col3:
        if st.button("清空牌組", key="diag_clear_deck"):
            _set_deck_entries([])
            st.session_state["diag_unparsed_lines"] = ()
            current_entries = []

    total_count = sum(card.count for card in current_entries)
    st.markdown(f"**目前編輯中牌組：{total_count} / {REQUIRED_DECK_SIZE} 張**")

    if not current_entries:
        st.info("請從上方「挑牌加入」或「貼上牌表匯入」建立 20 張牌組，即可開始即時診斷。")
        return

    encoded_deck = encode_deck_share_param(current_entries)
    share_query = "?" + urlencode(
        {"deck": encoded_deck, "era": selected_era, "tier": selected_tier}
    )
    with st.expander("無狀態分享連結參數與純文字匯出", expanded=False):
        st.code(share_query, language="text")
        st.code(format_decklist_text(current_entries), language="text")

    result = engine.diagnose_deck(
        DeckDiagnosisQuery(
            cards=tuple(current_entries),
            format_era_id=selected_era,
            tournament_tier=selected_tier,
            allow_invalid_deck_prediction=allow_invalid,
        )
    )
    _render_diagnosis_result(result)


def deck_diagnosis_page() -> None:
    """Page entrypoint for Streamlit navigation."""
    try:
        engine = load_engine(include_model=True)
        render_deck_diagnosis(engine)
    except ModelArtifactError as exc:
        st.error(f"非線性 ML 模型產物損毀或版本／特徵不相容：{exc}")
    except (AnalysisArtifactError, ReleaseArtifactError) as exc:
        st.error(f"無法載入 Gold DuckDB 牌組診斷資料：{exc}")


if __name__ == "__main__":
    deck_diagnosis_page()
