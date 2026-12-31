"""Card Browser page: paginated Gold DuckDB search and Card Print switcher."""

from __future__ import annotations

from dataclasses import replace

import streamlit as st

from analysis import (
    AnalysisArtifactError,
    AnalysisEngine,
    CardDetail,
    CardPrintRecord,
    CardRecord,
    CardSearchQuery,
    ReleaseArtifactError,
)
from app.runtime import load_engine

ALL_OPTION = "全部"
PAGE_SIZE_OPTIONS = (12, 24, 48)


def _selected_filter(value: str) -> str | None:
    return None if value == ALL_OPTION else value


def _step_page(delta: int) -> None:
    current = int(st.session_state.get("card_page", 1))
    st.session_state["card_page"] = max(1, current + delta)


def _format_card_option(card: CardRecord) -> str:
    badge = f"{card.print_count} 張 Card Print"
    meta_parts = [card.canonical_print_id, card.card_type]
    if card.element:
        meta_parts.append(card.element)
    if card.hp is not None:
        meta_parts.append(f"HP {card.hp}")
    return f"{card.card_name}（{' · '.join(meta_parts)}｜{badge}）"


def _format_print_option(card_print: CardPrintRecord) -> str:
    details = [card_print.print_id]
    if card_print.set_name:
        details.append(card_print.set_name)
    if card_print.rarity:
        details.append(card_print.rarity)
    if card_print.pack:
        details.append(card_print.pack)
    if card_print.is_canonical_print:
        details.append("代表卡面")
    return " · ".join(details)


def _render_card_detail(detail: CardDetail) -> None:
    card = detail.card
    st.subheader(f"{card.card_name}（Card）")
    st.caption(f"Card Name：{card.card_name} ｜ Card ID：`{card.card_id}`")

    left_col, right_col = st.columns([3, 2])

    with left_col:
        summary_lines = [
            f"- **種類**：{card.card_type}"
            + (f"（{card.trainer_type}）" if card.trainer_type else ""),
        ]
        if card.element:
            summary_lines.append(f"- **屬性**：{card.element}")
        if card.stage:
            evolve_suffix = f"（由 {card.evolves_from} 進化）" if card.evolves_from else ""
            summary_lines.append(f"- **階段**：{card.stage}{evolve_suffix}")
        if card.hp is not None:
            summary_lines.append(f"- **HP**：{card.hp}")
        if card.weakness:
            summary_lines.append(f"- **弱點**：{card.weakness}")
        if card.card_type == "pokemon":
            summary_lines.append(f"- **撤退費用**：{card.retreat_cost}")
        st.markdown("\n".join(summary_lines))

        if card.ability_name or card.ability_text:
            st.markdown(f"**特性 — {card.ability_name}**\n\n{card.ability_text}")

        if card.attacks:
            attack_lines = ["**招式**"]
            for attack in card.attacks:
                cost_text = f"[{''.join(attack.cost)}] " if attack.cost else ""
                damage_text = f"（{attack.damage}）" if attack.damage else ""
                effect_text = f" — {attack.effect}" if attack.effect else ""
                attack_lines.append(f"- {cost_text}**{attack.name}**{damage_text}{effect_text}")
            st.markdown("\n".join(attack_lines))

        if card.effect:
            st.markdown(f"**效果**\n\n{card.effect}")

    with right_col:
        prints_by_id = {card_print.print_id: card_print for card_print in detail.prints}
        print_ids = list(prints_by_id.keys())
        st.markdown(f"**Card Print 清單（共 {len(print_ids)} 張）**")

        if st.session_state.get("selected_print_id") not in prints_by_id and print_ids:
            st.session_state["selected_print_id"] = print_ids[0]

        selected_print_id = st.selectbox(
            "切換檢視 Card Print（異畫／復刻）",
            options=print_ids,
            format_func=lambda pid: _format_print_option(prints_by_id[pid]),
            key="selected_print_id",
        )
        active_print = prints_by_id[selected_print_id]

        if active_print.image_url:
            st.image(active_print.image_url, width=240)

        release_text = (
            active_print.set_release_date.strftime("%Y/%m/%d")
            if active_print.set_release_date is not None
            else "未標註"
        )
        era_text = active_print.format_era_id or "無（Promo）"
        print_lines = [
            f"- **Print ID**：`{active_print.print_id}`",
            f"- **系列**：{active_print.set_id} — {active_print.set_name or '未標註'}",
            f"- **Format Era**：{era_text}",
            f"- **發售日**：{release_text}",
            f"- **稀有度**：{active_print.rarity or '無'}",
            f"- **卡包**：{active_print.pack or '無'}",
            f"- **畫師**：{active_print.illustrator or '無'}",
        ]
        if active_print.url:
            print_lines.append(f"- **來源**：[Limitless 卡面]({active_print.url})")
        st.markdown("\n".join(print_lines))


def render_card_browser(engine: AnalysisEngine) -> None:
    """Render the Card Browser page backed directly by Gold DuckDB via AnalysisEngine."""
    st.title("卡牌檢索")
    st.caption(
        "直接查詢 Gold DuckDB 維度表，依 Card 去重檢索並切換同 Card 的多張異畫／復刻 Card Print。"
    )

    options = engine.card_filter_options()
    set_labels = {
        opt.set_id: f"{opt.set_id} — {opt.set_name}" if opt.set_name else opt.set_id
        for opt in options.sets
    }

    query_text = st.text_input(
        "關鍵字搜尋（卡名／特性／招式／效果）",
        value="",
        key="card_query",
    )

    filter_col1, filter_col2, filter_col3 = st.columns(3)
    with filter_col1:
        selected_set = st.selectbox(
            "系列",
            options=[ALL_OPTION, *(opt.set_id for opt in options.sets)],
            format_func=lambda v: ALL_OPTION if v == ALL_OPTION else set_labels[v],
            key="card_set_id",
        )
        selected_rarity = st.selectbox(
            "稀有度",
            options=[ALL_OPTION, *options.rarities],
            key="card_rarity",
        )
    with filter_col2:
        selected_type = st.selectbox(
            "種類",
            options=[ALL_OPTION, *options.card_types],
            key="card_type",
        )
        selected_pack = st.selectbox(
            "卡包",
            options=[ALL_OPTION, *options.packs],
            key="card_pack",
        )
    with filter_col3:
        selected_element = st.selectbox(
            "屬性",
            options=[ALL_OPTION, *options.elements],
            key="card_element",
        )
        page_size = int(
            st.selectbox(
                "每頁筆數",
                options=list(PAGE_SIZE_OPTIONS),
                index=0,
                key="card_page_size",
            )
        )

    filter_sig = (
        query_text.strip(),
        selected_set,
        selected_type,
        selected_element,
        selected_rarity,
        selected_pack,
        page_size,
    )
    if st.session_state.get("card_filter_sig") != filter_sig:
        st.session_state["card_filter_sig"] = filter_sig
        st.session_state["card_page"] = 1

    current_page = max(1, int(st.session_state.get("card_page", 1)))
    search_query = CardSearchQuery(
        query=query_text,
        set_id=_selected_filter(selected_set),
        card_type=_selected_filter(selected_type),
        element=_selected_filter(selected_element),
        rarity=_selected_filter(selected_rarity),
        pack=_selected_filter(selected_pack),
        page=current_page,
        page_size=page_size,
    )
    result = engine.search_cards(search_query)

    if result.total_count == 0:
        st.info("查無符合條件的 Card，請放寬篩選條件。")
        return

    if current_page > result.total_pages:
        st.session_state["card_page"] = result.total_pages
        result = engine.search_cards(replace(search_query, page=result.total_pages))

    nav_left, nav_mid, nav_right = st.columns([1, 3, 1])
    with nav_left:
        st.button(
            "上一頁",
            key="card_prev_page",
            disabled=result.page <= 1,
            on_click=_step_page,
            args=(-1,),
        )
    with nav_mid:
        st.markdown(
            f"**共 {result.total_count} 張 Card（第 {result.page} / {result.total_pages} 頁）**"
        )
    with nav_right:
        st.button(
            "下一頁",
            key="card_next_page",
            disabled=result.page >= result.total_pages,
            on_click=_step_page,
            args=(1,),
        )

    cards_by_id = {card.card_id: card for card in result.items}
    card_ids = list(cards_by_id.keys())

    # Show concise table-like markdown summary of current page's Cards
    list_rows = [
        f"- **{_format_card_option(card)}**"
        for card in result.items
    ]
    st.markdown("\n".join(list_rows))

    if st.session_state.get("selected_card_id") not in cards_by_id:
        st.session_state["selected_card_id"] = card_ids[0]
        st.session_state.pop("selected_print_id", None)

    selected_card_id = st.selectbox(
        "選擇要檢視的 Card",
        options=card_ids,
        format_func=lambda cid: _format_card_option(cards_by_id[cid]),
        key="selected_card_id",
    )

    detail = engine.get_card_detail(selected_card_id)
    if detail is not None:
        st.divider()
        _render_card_detail(detail)


def card_browser_page() -> None:
    """Page entrypoint for Streamlit navigation."""
    try:
        engine = load_engine()
    except (AnalysisArtifactError, ReleaseArtifactError) as exc:
        st.error(f"無法載入 Gold DuckDB 卡牌資料：{exc}")
        return
    render_card_browser(engine)


if __name__ == "__main__":
    card_browser_page()
