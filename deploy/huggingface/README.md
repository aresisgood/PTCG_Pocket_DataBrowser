---
title: PTCG Pocket Meta Intelligence
emoji: ⚡
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
short_description: PTCG Pocket 賽事環境分析、對戰矩陣與無狀態牌組診斷平台
---

# PTCG Pocket Meta Intelligence

Pokémon TCG Pocket 賽事環境情報與無狀態牌組診斷平台。本 Space 透過自訂 `Dockerfile` 執行 Streamlit + Plotly 互動儀表板，啟動時自動自 [GitHub Releases](https://github.com/aresisgood/PTCG_Pocket_DataBrowser/releases) 拉取最新通過 Fail-Closed 閘門與 SHA-256 校驗的 `analytics.duckdb` 與 `model.joblib` 產物。

- 程式碼與完整架構說明：[aresisgood/PTCG_Pocket_DataBrowser](https://github.com/aresisgood/PTCG_Pocket_DataBrowser)
