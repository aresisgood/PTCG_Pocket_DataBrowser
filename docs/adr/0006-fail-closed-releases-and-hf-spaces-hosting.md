---
status: accepted
date: 2026/12/31
---

# 採 Fail-Closed GitHub Releases 閘門與 Hugging Face Spaces Docker 公開託管

每週排程管線採 Fail-Closed 策略：僅在 Pandera 品質檢查、per-set 完整性守衛、dbt tests 與模型驗證全數通過後，才發佈帶 `manifest.json` 的版本化產物（`analytics.duckdb`、`model.joblib`）至 GitHub Releases；任何檢查失敗即中止發佈，線上持續服務上一版已驗證產物。公開儀表板則以自訂 `Dockerfile` 部署於 Hugging Face Spaces（免費 CPU 空間），啟動時拉取最新已驗證 Release。

## Considered Options

- **Streamlit Community Cloud**：設定最簡便，但免費記憶體較緊（同時跑 DuckDB + LightGBM + SHAP 有 OOM 風險）且無法直接以自訂 `Dockerfile` 部署。
- **Render 免費 Docker Web Service**：支援自訂 `Dockerfile`，但免費層記憶體偏小且短時間閒置即休眠，影響面試官開啟 Live Demo 的冷啟動體驗。

## Consequences

- 免費環境下仍保有較充裕的記憶體空間運作 DuckDB、LightGBM 與 SHAP，並同步驗證 Docker 容器化交付流程。
- 需建立免費 Hugging Face 帳號並於 GitHub Actions 設定發佈後的 Space 重建／同步觸發機制，並於部署時再次確認當下免費方案配額。
