"""Streamlit multi-page application skeleton for PTCG Pocket Meta Intelligence."""

from __future__ import annotations

import streamlit as st

from app.pages.card_browser import card_browser_page


def main() -> None:
    st.set_page_config(
        page_title="PTCG Pocket Meta Intelligence",
        layout="wide",
    )
    navigation = st.navigation(
        [
            st.Page(
                card_browser_page,
                title="卡牌檢索",
                url_path="cards",
                default=True,
            ),
        ]
    )
    navigation.run()


main()
