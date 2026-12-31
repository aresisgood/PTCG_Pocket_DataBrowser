"""Streamlit multi-page application for PTCG Pocket Meta Intelligence."""

from __future__ import annotations

import streamlit as st


def main() -> None:
    st.set_page_config(
        page_title="PTCG Pocket Meta Intelligence",
        layout="wide",
    )
    navigation = st.navigation(
        [
            st.Page(
                "pages/meta_overview.py",
                title="環境總覽",
                url_path="meta",
                default=True,
            ),
            st.Page(
                "pages/card_browser.py",
                title="卡牌檢索",
                url_path="cards",
            ),
        ]
    )
    navigation.run()


main()
