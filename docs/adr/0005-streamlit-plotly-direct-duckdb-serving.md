---
status: accepted
date: 2026/12/31
---

# 以 Streamlit + Plotly 單一應用直連 DuckDB 與預測引擎取代 FastAPI／原生前端

對外分析儀表板與無狀態牌組診斷改採單一 Python 應用（Streamlit + Plotly）直接查詢 Gold 層 DuckDB 產物並呼叫分析／LightGBM 引擎，以單一容器部署至公開免費託管平台，並移除原有的 FastAPI REST API 與原生 HTML/JS 前端。

## Considered Options

- **FastAPI + React / TypeScript 前端**：視覺客製度與 REST API 完整性最高，但前後端分離重寫四個互動分析頁會佔用約 1.5 週，壓縮 DE 管線與資料分析深度。
- **FastAPI + Streamlit 雙服務共存**：雖能兼顧 OpenAPI 與 BI 儀表板，但在零成本託管環境下維護雙行程與跨服務通訊會增加運維負擔。

## Consequences

- 技術棧全數收斂至 Python + SQL，降低維護成本並確保在 3–4 週工期內完成高品質互動圖表（Meta 四象限、對戰熱力圖、Tech Card Lift、SHAP 歸因）與公開 Live Demo。
- 原有 `api/` 與 `web/` 程式碼與對應測試將於重構過程中逐步退場，對外服務邊界改由 `analysis` 核心引擎與 Streamlit 應用層承接。
