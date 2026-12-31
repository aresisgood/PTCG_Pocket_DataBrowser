---
status: accepted
date: 2026/12/31
---

# 以 Dagster 搭配 GitHub Actions 與 GitHub Releases 編排管線與存放產物

本專案採用 Dagster（含 `dagster-dbt`）定義端對端資產血緣（爬蟲擷取 → 資料品質閘門 → dbt 建模 → ML 訓練），日常透過 GitHub Actions 定時排程免費觸發，並將版本化 Parquet、DuckDB 與模型產物發佈至 GitHub Releases，不再將大型資料檔提交進 Git 主分支。

## Considered Options

- **輕量 Python Pipeline CLI + GitHub Actions**：實作最單純，但缺乏專業資料編排工具的資產血緣與本機監控介面（`dagster dev`）。
- **Apache Airflow（Docker Compose）**：傳統企業採用率高，但容器資源需求重、與 DuckDB 檔案型架構整合成本高，且不易在免費 CI 上公開定時運行。

## Consequences

- 兼顧 DE 履歷對現代 Orchestrator 與 Asset Lineage 的展示需求，同時維持新台幣 0 元營運成本與可回滾的歷史資料版本。
- 開發與 CI 環境須鎖定與 Dagster／`dbt-duckdb` 相容的 Python 版本（如 Python 3.11 / 3.12）。
