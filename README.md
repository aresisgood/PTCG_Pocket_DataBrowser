# PTCG Pocket Meta Intelligence

> 零維護成本、可公開互動的 Pokémon TCG Pocket 賽事環境情報與無狀態牌組分析平台（Data Engineering & Data Analytics 作品集專案）。

本專案透過現代分析資料堆疊（**Parquet + DuckDB + dbt-duckdb + Dagster + LightGBM/SHAP + Streamlit/Plotly**）建構端對端資料管線與互動儀表板，提供 `Format Era` 切片分析、Empirical Bayes 校準對戰矩陣、`Consensus Decklist` 與 Tech Card Win-Rate Lift，以及無狀態牌組診斷與對稱非線性勝率估計。

---

## 公開 Demo 與上線狀態

- **部署架構**：自訂 `Dockerfile`（非 root UID `1000`、port `7860`）託管於 Hugging Face Spaces，容器啟動時自動自 [GitHub Releases](https://github.com/aresisgood/PTCG_Pocket_DataBrowser/releases) 下載最新通過 Fail-Closed 閘門與 SHA-256 校驗的 `analytics.duckdb`、`model.joblib` 與 `manifest.json`。
- **目前狀態**：本分支已完成退場舊系統（Contract）、CI 全線驗證、Docker 容器冒煙與每週排程工作流建置；待推送至 `main` 後執行首次 90 天歷史回補（`weekly-release.yml`）並設定 `HF_TOKEN`／`HF_SPACE_ID`，即可正式啟用公開 Live Demo 並補上線上畫面截圖／GIF。
- **本機 1 分鐘體驗**：無需任何雲端帳號或外網爬蟲，可直接透過合成資料建置完整驗證版 Release 並啟動全部五個互動頁面（見下方[本機快速啟動](#本機快速啟動)）。

---

## 五頁互動分析平台

所有頁面皆為 `analysis.AnalysisEngine` 的薄適配層（ADR-0005），不混入 SQL 查詢、特徵工程或統計公式，並於側邊欄固定顯示 `manifest.json` 提供的資料版本、更新時間（`YYYY/MM/DD HH:MM UTC`）、涵蓋賽事區間與模型基準摘要：

| 頁面 | 路徑 | 核心分析功能 |
| --- | --- | --- |
| **環境總覽** | `/meta` | 依 `Format Era`、規模層級（`Eligible Tournament` ≥50 人／Standard 50–127 人／Major ≥128 人）、時間視窗（7／14／30 天／全 Era）與階段（Swiss／Top Cut）篩選；Meta 四象限散點圖（環境佔比 vs. `Non-Mirror Win Rate`）與週次趨勢折線圖，並列呈現 `Draw Rate` 與有效場數。 |
| **對戰矩陣** | `/matchups` | Top N 主流 `Archetype` 雙向對戰勝率熱力圖；對角線標記 `Mirror Match`，每格同時呈現 Empirical Bayes 校準勝率、原始勝負場數與 Wilson 95% 信賴區間。 |
| **原型深潛** | `/archetype` | 檢視單一 `Archetype` 於特定 `Format Era` 的 `Consensus Decklist`（每張 `Card` 的採用率、投入時平均張數與 Core／Flex／Tech 分類）以及 **Tech Card Win-Rate Lift**（帶卡 vs. 不帶卡的 `Non-Mirror Win Rate` 與進 Top Cut 機率差異與信賴區間）。 |
| **牌組診斷室** | `/diagnosis` | 無狀態輸入／貼上牌表即時診斷（支援 URL 參數分享，無需登入或寫入資料庫）：自動檢查 PTCG Pocket 構築規則（20 張、同一 `Card Name` 跨不同規則 `Card` 與異畫 `Card Print` 合計限 2 張、至少 1 張 Basic 寶可夢）、異畫正規化至 `Card` 粒度、加權 `Consensus Decklist` 原型辨識、Empirical Bayes 校準預期勝率 + 對稱 LightGBM 估計 + SHAP 正負歸因條狀圖。 |
| **卡牌檢索** | `/cards` | 直連 Gold DuckDB 後端分頁篩選（關鍵字／效果全文、系列、種類、屬性、稀有度、卡包），以 `Card` 為單位呈現並支援展開檢視同機能的所有異畫／復刻 `Card Print`。 |

---

## 系統架構與資料血緣

### 端對端系統架構

```mermaid
flowchart LR
    subgraph Upstream["上游資料來源"]
        L1["Limitless TCG 卡池網頁"]
        L2["Limitless Tournament API"]
    end

    subgraph Orchestration["Dagster + GitHub Actions 每週排程"]
        S["scraper<br/>增量擷取 ＋ per-set 守衛"]
        B["Bronze 分區 Parquet<br/>cards / tournaments / entries / entry_cards / matches"]
        P["Pandera 品質閘門"]
        D["dbt-duckdb<br/>staging → intermediate → marts ＋ 195 項測試"]
        G["Staging Gold DuckDB<br/>analytics.duckdb"]
        M["Symmetric LightGBM<br/>Time-based Split ＋ SHAP"]
        Gate["Fail-Closed Release Gate<br/>SHA-256 ＋ manifest.json"]
    end

    subgraph Serving["零成本公開交付"]
        R["GitHub Releases<br/>data-vYYYYMMDD"]
        App["Streamlit + Plotly 容器<br/>Hugging Face Spaces (port 7860)"]
        Eng["AnalysisEngine<br/>唯讀 DuckDB ＋ 選用模型"]
    end

    L1 --> S
    L2 --> S
    S --> B --> P --> D --> G --> M --> Gate
    G --> Gate
    Gate -->|"全數通過才發佈"| R
    R -->|"啟動拉取 ＋ SHA-256 驗證快取"| App
    App --> Eng
```

### Dagster（`dagster-dbt`）資產血緣圖

```mermaid
flowchart TD
    RC["raw_card_catalog"] --> VBC["bronze/cards<br/>(Pandera)"]
    RT["raw_tournament_bronze"] --> VBT["bronze/tournaments, entries,<br/>entry_cards, matches (Pandera)"]

    VBC --> STGC["stg_card_prints"]
    VBT --> STGT["stg_tournaments · stg_entries<br/>stg_entry_cards · stg_matches"]

    STGC --> INTC["int_card_fingerprints"]
    STGC --> DFE["dim_format_era"]
    INTC --> DC["dim_card"]
    INTC --> DCP["dim_card_print"]

    STGT --> INTT["int_tournament_eligibility"]
    DFE --> INTT
    INTT --> DT["dim_tournament"]
    STGT --> INTE["int_eligible_decklist_entries"]
    DT --> INTE
    STGT --> INTM["int_match_perspectives"]
    DT --> INTM

    INTE --> FE["fct_entries"]
    INTE --> FEC["fct_entry_cards"]
    DCP --> FEC
    INTM --> FM["fct_matches"]

    FE --> MMS["mart_meta_summary"]
    FM --> MMS
    FM --> MMU["mart_matchups<br/>(Empirical Bayes + Wilson 95% CI)"]
    FEC --> MAC["mart_archetype_consensus"]
    FEC --> MCL["mart_card_lift"]
    FM --> MCL

    DC --> ML["matchup_lgbm_model<br/>(Time-based Split + SHAP)"]
    FE --> ML
    FEC --> ML
    FM --> ML

    MMS --> REL["release_bundle<br/>(Fail-Closed Gate → manifest.json)"]
    MMU --> REL
    MAC --> REL
    MCL --> REL
    ML --> REL
```

---

## Before / After 重構量化對比

| 構面 | 重構前（既有基準） | 重構後（本平台） |
| --- | --- | --- |
| **卡池完整性（`A1`／`P-A` 修復）** | 僅比對總張數是否縮水，導致 `A1` 與 `P-A` 靜默遺失；舊分析快照中 **290 / 1,403（20.7%）** 牌組卡片參照查無資料。 | 增量擷取 ＋ **per-set 完整性守衛**（任一既定系列消失或異常縮水即中止發佈）＋ Pandera schema 檢核。 |
| **卡牌粒度與異畫去重** | 3,900 張 `Card Print` 中有 **1,747 張（44.8%）** 為異畫／復刻，全部被當成獨立卡片稀釋分類與統計。 | 於 `int_card_fingerprints` 切分三層粒度：**`Card Print` → `Card` → `Card Name`**；異畫合併至 `Card`、同名但不同規則的 `Card` 分開計算並共享 2 張構築上限。 |
| **卡庫載入方式** | 前端一次下載整包 **~4.1 MB** `data/cards.json` 並於瀏覽器端過濾。 | Streamlit 透過 `AnalysisEngine` 直連 Gold DuckDB 執行後端 SQL 多條件篩選與分頁查詢。 |
| **賽事範圍與指標口徑** | 僅覆寫最新 **40 場**（`2026/07/03`–`2026/07/13`，12,434 場對局），混入 `format = "CUSTOM"`，丟棄日期／階段／平手與 99% 玩家牌表，且 `Mirror Match` 強計 50%。 | Hive 分區 Bronze Parquet 完整保留所有賽事、選手 `Submitted Decklist` 與對局階段／平手；支援近 90 天回補與每週依 `tournament_id` 冪等增量；於 dbt 層嚴格篩選 `Eligible Tournament` 與 `Format Era`，獨立輸出 `Non-Mirror Win Rate` 與 `Draw Rate`。 |
| **統計校準與 ML 模型** | 未平滑查表 Log-loss **1.55**（小樣本 0%/100% 懲罰嚴重）；線性邏輯迴歸（隨機切分）AUC 約 **0.55**、Log-loss 約 **0.69**，數學上無法表達屬性相剋與非遞移對局。 | 對戰矩陣與 Tech Card Lift 全面採 **Empirical Bayes（Beta-Binomial）＋ Wilson 95% CI**；ML 改採基於真實 20 張 `Submitted Decklist` 與屬性弱點交互特徵的**對稱 LightGBM**（嚴格反對稱 `P(A,B)+P(B,A)=1`）＋ **SHAP 歸因**，並以 **Time-based Split** 在每次 Release 自動輸出四種方法對照報告。 |
| **資料治理與版控體積** | `data/cards.json`（4.1 MB）、`data/analysis.json`（789 KB）、`data/model.joblib`（95 KB）直接進 Git；無編排器與自動化排程。 | Git 主分支 **0 筆大型資料檔**；Dagster + GitHub Actions 每週排程 Fail-Closed 發佈至 GitHub Releases，產物具 SHA-256 校驗與版本回滾能力。 |
| **系統邊界與維護成本** | 混合 FastAPI + SQLite CRUD + 原生 HTML/JS 前端（雙層狀態與樣板維護）。 | 收斂為純分析平台（ADR-0001、ADR-0005）：移除 `api/`、`web/` 與 SQLite CRUD，單一 Python + SQL 技術棧、營運成本 **新台幣 0 元**。 |

> **關於最新實測模型指標**：首次於 `main` 觸發 `weekly-release.yml` 完成 90 天真實歷史回補後，系統會自動把四種方法（原始查表、Empirical Bayes、線性基準、對稱 LightGBM）於嚴格 Time-based Split 下的實測 AUC、Log-loss 與 Brier Score 寫入 `manifest.json` 與該版 GitHub Release Notes。

---

## 誠實模型限制說明

1. **卡牌遊戲的固有隨機性**：PTCG Pocket 單局勝負高度受起手抽濾、先後手與硬幣結果影響，對戰模型 AUC 存在結構性上限，不應將預測勝率解讀為必勝保證。
2. **歷史樣本代表性**：所有統計指標與模型特徵皆來自 Limitless TCG 公開賽事的 `Eligible Tournament` 樣本，可能與天梯環境或新卡包剛發售前幾日的未定型環境有所落差。
3. **小樣本與資料外牌組**：對戰矩陣與 Tech Card Lift 一律附上有效場數與 95% 信賴區間；對於資料外自製牌組，查表分類無法對應時仍會提供 LightGBM 結構估計與 SHAP 歸因，並於介面明確標示限制與信心分級。
4. **優雅降級與 Fail-Closed**：缺少選用模型檔時系統仍可正常執行統計分析與查表預測；但若模型或 Release 產物損毀、SHA-256 不符或 schema 版本不相容，系統採 Fail-Closed 明確報錯而非靜默輸出錯誤估計。

---

## 本機快速啟動

本專案鎖定 Python 3.11 / 3.12（`.python-version`），使用 `uv` 與 `uv.lock` 管理相依套件。

### 1. 安裝相依套件

```bash
uv sync --locked
```

### 2. 以合成資料一鍵建置驗證版 Release 並啟動儀表板

此步驟會完整執行 Dagster 資產圖（合成卡池與賽事 → Pandera 品質閘門 → `dbt build` 20 個模型與 195 項測試 → LightGBM 訓練評估 → Fail-Closed Release Gate 輸出 `data/release/`），不需外網連線：

```bash
uv run --locked python -m orchestration.synthetic_smoke --output-dir data/release
uv run --locked streamlit run app/main.py
```

開啟 `http://localhost:8501` 即可操作全部五個互動頁面，並於左側檢視已驗證的 `manifest.json` 資料版本資訊。

### 3. 檢視 Dagster 資產血緣介面（選用）

```bash
uv run --locked dagster dev
```

### 4. 執行真實資料管線（選用）

```bash
# 執行近 90 天完整回補並產出驗證版 Release bundle 至 data/release/
uv run --locked python -m orchestration --lookback-days 90
```

執行期環境變數參考 [`.env.example`](.env.example)（載入優先順序：`PTCG_DUCKDB_PATH` > `PTCG_RELEASE_DIR` > `PTCG_RELEASE_REPO` > 專案預設目錄）。

---

## 測試、CI 與 Docker 容器驗證

### 本機品質檢查指令

```bash
uv run --locked ruff check .
uv run --locked mypy
uv run --locked pytest --cov=scraper --cov=analysis --cov=app --cov=orchestration --cov-report=term-missing
```

### CI 工作流（`.github/workflows/tests.yml`）

每次 `push` 與 `pull_request` 自動執行三個階段：

1. **`lint`**：`ruff check .` 程式碼風格與靜態檢查。
2. **`pytest`（Python 3.11 / 3.12 矩陣）**：`mypy` 型別檢查 ＋ 完整測試套件（含爬蟲守衛、Pandera、`dbt build`、`AnalysisEngine`、LightGBM/SHAP、Dagster Fail-Closed Gate 與全部五頁 Streamlit `AppTest`）。
3. **`dbt-and-docker-smoke`**：執行 `python -m orchestration.synthetic_smoke` 驗證端對端 `dbt build` 與 Release bundle → 建置 `Dockerfile` → 掛載合成 Release 啟動容器，驗證 `HEALTHCHECK` 轉為 `healthy`、`/_stcore/health` 回傳 `ok`、容器以非 root UID `1000` 執行，且容器內可正常載入 Gold DuckDB 與 LightGBM（`libgomp1`）。

### 本機建置與執行 Docker 容器

```bash
# 建置映像
docker build -t ptcg-pocket-databrowser .

# 方式 A：掛載本機已驗證 Release 目錄（零外網依賴）
docker run --rm -p 7860:7860 \
  -v "$(pwd)/data/release:/app/release:ro" \
  -e PTCG_RELEASE_DIR=/app/release \
  ptcg-pocket-databrowser

# 方式 B：啟動時自動拉取 GitHub Releases 最新已驗證產物
docker run --rm -p 7860:7860 \
  -e PTCG_RELEASE_REPO=aresisgood/PTCG_Pocket_DataBrowser \
  ptcg-pocket-databrowser
```

---

## 每週排程部署與託管配額確認

### 自動排程與發佈流程（`.github/workflows/weekly-release.yml`）

- **排程節奏**：每週一 `02:00 UTC`（台灣時間 `10:00`）自動執行，並支援 `workflow_dispatch` 手動觸發（可自訂 `lookback_days`、`release_version` 與 `dry_run`）。
- **Fail-Closed 保障**：僅當 per-set 卡池守衛、Pandera 品質驗證、`dbt build` 全套模型與資料測試、Time-based Split 模型驗證與 SHA-256 校驗全數通過時，才發佈 `data-vYYYYMMDD` GitHub Release 並同步部署至 Hugging Face Spaces；任何步驟失敗即中止發佈，線上持續服務上一版已驗證產物。
- **啟用 Hugging Face Spaces 自動同步所需設定**：
  1. 於 GitHub Repository Settings → Secrets 新增 `HF_TOKEN`（具備目標 Space 寫入權限的 Hugging Face Access Token）。
  2. 於 GitHub Repository Settings → Variables 新增 `HF_SPACE_ID`（格式：`owner/space-name`）。
  3. Space 設定範本位於 [`deploy/huggingface/README.md`](deploy/huggingface/README.md)（`sdk: docker`、`app_port: 7860`）。

### 託管平台配額核對紀錄（2026/12/31 確認）

| 服務 | 規格與配額 | 備註與注意事項 |
| --- | --- | --- |
| **GitHub Actions** | 公開儲存庫標準 Ubuntu Runner 免費使用。 | 搭配 `actions/cache@v4` 保存增量 Bronze Parquet 分區，避免每週重複重抓歷史賽事。 |
| **GitHub Releases** | 單一 Release Asset 上限 **2 GiB**；公開儲存庫無總儲存容量與 CDN 流量硬上限，且**不佔用 Git LFS 配額**。 | 單版 `analytics.duckdb` + `model.joblib` + `manifest.json` 遠小於上限，適合長期版本保存與回滾。 |
| **Hugging Face Spaces（Docker / CPU Basic）** | CPU Basic 硬體規格為 **2 vCPU / 16 GB RAM / 50 GB 暫時性磁碟**；連續無流量約 **48 小時自動休眠**（喚醒冷啟動約 30–60 秒）；容器必須以非 root UID `1000` 監聽 port `7860`。 | 暫時性磁碟重啟會清空，本容器啟動時會自動從 GitHub Releases 重新拉取並以 SHA-256 驗證快取。**方案權限提醒**：Hugging Face 近年已收緊免費個人帳號建立／執行 Docker SDK Spaces 的權限（部分情境需 PRO 方案，月費約 USD $9），部署前請於 Hugging Face 帳號確認當下 Docker Space 建立配額；若免費層受限，本標準 `Dockerfile` 亦可不改程式碼直接部署至其他支援 Docker 的平台。 |

---

## 領域詞彙與架構決策紀錄（ADR）

- 領域詞彙表（Ubiquitous Language）：[`CONTEXT.md`](CONTEXT.md)

| ADR | 決策主題 | 狀態 |
| --- | --- | --- |
| [ADR-0001](docs/adr/0001-analytics-platform-stateless-scope.md) | 聚焦為純賽事分析平台並移除個人牌組 CRUD | Accepted (`2026/12/31`) |
| [ADR-0002](docs/adr/0002-duckdb-parquet-dbt-data-stack.md) | 採用 Parquet + DuckDB + `dbt-duckdb` 作為分析資料堆疊 | Accepted (`2026/12/31`) |
| [ADR-0003](docs/adr/0003-dagster-github-actions-releases.md) | 以 Dagster 搭配 GitHub Actions 與 GitHub Releases 編排管線與存放產物 | Accepted (`2026/12/31`) |
| [ADR-0004](docs/adr/0004-empirical-bayes-and-lightgbm-prediction.md) | 採 Empirical Bayes 校準統計與對稱 LightGBM 雙軌估計並以時間切分驗證 | Accepted (`2026/12/31`) |
| [ADR-0005](docs/adr/0005-streamlit-plotly-direct-duckdb-serving.md) | 以 Streamlit + Plotly 單一應用直連 DuckDB 與預測引擎取代 FastAPI／原生前端 | Accepted (`2026/12/31`) |
| [ADR-0006](docs/adr/0006-fail-closed-releases-and-hf-spaces-hosting.md) | 採 Fail-Closed GitHub Releases 閘門與 Hugging Face Spaces Docker 公開託管 | Accepted (`2026/12/31`) |
