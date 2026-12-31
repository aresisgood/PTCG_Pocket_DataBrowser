# PTCG Pocket DataBrowser

這是一個以 Python 後端與資料管線為核心的作品集專案，用於探索 Pokémon TCG Pocket 卡牌、賽事結果、牌組原型，以及提供輕量的牌組表現估計。

## 專案特色

- 以 FastAPI + SQLModel 建構 API，提供牌組 CRUD、健康狀態、預測與環境（meta）端點
- 可續跑的資料蒐集流程，包含驗證、checkpoint 與失敗 URL 追蹤
- 賽事資料彙整與選用的 ML 產物，供 API 的環境與預測回應使用
- 著重後端品質實務：pytest 覆蓋率、Docker 打包，以及在 Python 3.11 與 3.12 上執行的 GitHub Actions

## 系統架構

```mermaid
flowchart LR
    S["Limitless TCG"] --> C["scraper"]
    C --> D1["cards.json"]
    C --> D2["tournament dataset"]
    D2 --> A["analysis"]
    A --> D3["analysis.json / model.joblib"]
    D1 --> API["FastAPI"]
    D3 --> API
    API --> DB["SQLite"]
    API --> WEB["靜態網頁介面 Static web client"]
```

## ETL 資料流程

```mermaid
flowchart LR
    F["擷取 Fetch"] --> P["解析 Parse"]
    P --> V["驗證 Validate"]
    V --> C["檢查點 Checkpoint"]
    C --> O["輸出 Output"]
    O --> M["彙整／模型 Aggregate / Model"]
    M --> API["REST API"]
```

## 在本機執行

本專案支援 Python 3.11 與 3.12，並以 `pyproject.toml` 與 `uv.lock` 集中管理相依套件。先同步環境，再啟動 API：

```bash
uv sync --locked
uv run uvicorn api.main:app --port 8000
```

API 位於 `http://localhost:8000`；互動式 API 文件位於 `http://localhost:8000/docs`。靜態用戶端在 `web/`，可使用任一本機靜態檔案伺服器提供服務。

選用的資料庫設定如下：

```bash
DATABASE_URL=sqlite:///data/decks.db
```

未設定時，應用程式會使用 `data/` 下的絕對 SQLite 路徑。

## 蒐集與分析資料

卡牌爬蟲從 [Limitless TCG](https://pocket.limitlesstcg.com) 讀取資料。它會將卡牌資料寫入 `data/cards.json`、將進度記錄在 `data/cards.checkpoint.json`，並將無法蒐集的 URL 寫入 `data/failed_urls.json`。所有檔案皆為原子寫入，中斷不會留下半截的 JSON。

不變式：**一次不完整的蒐集永遠不會取代完整的卡池**。具體保障如下。

- 加上 `--no-resume` 的整批重爬會把進度暫存到 `data/cards.fresh.checkpoint.json`，只在完整跑完後才覆寫權威檔案。中途按 Ctrl+C 時 `data/cards.json` 與 checkpoint 保持原狀；暫存檔留在原地供檢查，但**不會**被後續執行自動續用（重跑會從權威 checkpoint 開始）。成功發布後暫存檔會被清除，因為此時它只是過期的子集。
- 預設（resume）模式的中斷會把進度寫回 `data/cards.checkpoint.json`，重新執行即可續爬。
- 發布前會比對張數：若結果少於既有 `data/cards.json` 或 checkpoint 的張數（例如只用 `--set`／`--test` 重爬局部卡包，或大量抓取失敗），發布會被拒絕。確認要縮小卡池時，加上 `--allow-shrink` 重跑；在 resume 模式下這不會重抓任何卡片。
- 空結果永不發布，`--allow-shrink` 也不例外 — 每張都抓取失敗與網站消失無法區分。
- 權威的 `data/cards.json` 若無法解析，蒐集會直接中止而不是當成 0 張（否則守衛會失效）；checkpoint 無法解析只會失去它的尺寸投票權，並記錄警告，以免卡住重建。
- 中斷時**不會**寫 `data/failed_urls.json`：部分失敗清單覆蓋權威清單是同一類破壞，而中斷時的失敗清單本來就不耐久（下次執行會重抓那些 URL）。失敗張數仍會出現在中斷訊息中。


```bash
python -m scraper --test
python -m analysis
```

`python -m scraper --test` 是一次小規模的資料蒐集。一般爬蟲支援可續跑的 checkpoint、系列選擇與不續跑模式；請執行 `python -m scraper --help` 查看命令列選項。分析需要先蒐集 `data/tournaments/dataset.json`，接著會建立 `data/analysis.json`；ML 訓練也可能額外建立 `data/model.joblib`。

執行期分析統一由 `analysis.AnalysisEngine` 的 `predict()` 與 `meta()` 介面提供。`analysis.json` 使用 schema version 1 並在載入時驗證；`model.joblib` 是選用產物，缺少時仍可使用查表預測，但存在且版本、特徵 schema 或內容不相容時會明確回報錯誤。

## API

| 方法 | 路徑 | 用途 |
| --- | --- | --- |
| `GET` | `/api/health` | 應用程式健康狀態 |
| `GET/POST` | `/api/decks` | 列出或建立牌組 |
| `GET/PUT/DELETE` | `/api/decks/{id}` | 讀取、完整取代或刪除單一牌組 |
| `POST` | `/api/predict` | 估計牌組表現 |
| `GET` | `/api/meta` | 回傳目前的牌組原型環境資料 |

## 測試與品質檢查

以下指令可執行完整測試套件（含覆蓋率）、`ruff` 風格檢查與 `mypy` 靜態型別檢查：

```bash
uv run ruff check .
uv run mypy
uv run pytest --cov=scraper --cov=analysis --cov=api --cov-report=term-missing
```

儲存庫也包含 GitHub Actions 工作流程，自動於 Python 3.11 與 3.12 執行測試套件、覆蓋率、`ruff`、`mypy` 與 Docker 容器建置冒煙檢查。

## Docker

以下指令可建置並執行 API 容器：

```bash
docker build -t ptcg-pocket-databrowser .
docker run --rm -p 8000:8000 ptcg-pocket-databrowser
```

上述映像已完成實際建置與執行驗證：`/api/health` 回傳 `{"status":"ok"}`、容器 `HEALTHCHECK` 為 `healthy`，且服務以非 root 的 `app` 使用者執行。驗證完成後已移除測試容器。

## 資料與模型說明

本專案使用來自 [Limitless TCG tournament API](https://play.limitlesstcg.com) 的已蒐集 Pokémon TCG Pocket 賽事樣本。單場對局結果變異很大：查表法與選用 ML 模型的 AUC 都約為 **0.55**，因此兩者都不能可靠地區分牌組是否成功。查表法在已看過的對戰組合上略佳，但在樣本很小的 0%/100% 儲存格中可能校準不佳。ML 模型的 log-loss 為 **0.69**；查表法的 log-loss 為 **1.55**。ML 模型可涵蓋約 **25%** 未被查表法看過的對戰組合。這些訊號會一併呈現，而非當作虛假的精確保證。

## 限制

- 結果描述的是已蒐集的賽事樣本，不保證未來結果。
- SQLite 是此儲存庫已驗證的資料持久化後端。
- ML 模型為選用項目；沒有模型產物時，API 的 ML 輸出會回傳 `null`。

此儲存庫沒有公開部署；文件記載的持久化設定為 SQLite。
