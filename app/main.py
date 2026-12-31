"""Streamlit multi-page application for PTCG Pocket Meta Intelligence."""

from __future__ import annotations

import streamlit as st

from app.runtime import render_release_status_sidebar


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
                "pages/matchup_matrix.py",
                title="對戰矩陣",
                url_path="matchups",
            ),
            st.Page(
                "pages/archetype_deep_dive.py",
                title="原型深潛",
                url_path="archetype",
            ),
            st.Page(
                "pages/deck_diagnosis.py",
                title="牌組診斷室",
                url_path="diagnosis",
            ),
            st.Page(
                "pages/card_browser.py",
                title="卡牌檢索",
                url_path="cards",
            ),
        ]
    )
    render_release_status_sidebar()
    navigation.run()


main()
