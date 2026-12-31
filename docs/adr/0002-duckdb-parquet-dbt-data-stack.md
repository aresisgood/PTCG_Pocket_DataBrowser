---
status: accepted
date: 2026/12/31
---

# 採用 Parquet + DuckDB + dbt-duckdb 作為分析資料堆疊

本專案以 Parquet 儲存原始與分層資料，並透過 `dbt-duckdb` 在 DuckDB 中完成 `staging → intermediate → marts` SQL 建模與自動化資料測試，產出輕量分析產物供儀表板與無狀態預測服務查詢。

## Considered Options

- **PostgreSQL + `dbt-postgres`**：貼近台灣企業常見關聯式資料庫，但免費雲端層受限於容量與休眠冷啟動，且不易呈現欄式儲存與資料湖分層。
- **BigQuery + `dbt-bigquery`**：履歷辨識度高，但受限於 Sandbox 過期規則與雲端帳單風險，且不利面試官在本機無帳號一鍵重現。

## Consequences

- 專案能以新台幣 0 元維持長期公開運作，並支援在本機單一指令重現完整 ETL 與 dbt 建模流程。
- 所有核心商業邏輯封裝在標準 SQL 與 dbt 模型／測試中，未來若遷移至 BigQuery、Snowflake 或 PostgreSQL 僅需替換 dbt adapter。
