---
status: accepted
date: 2026/12/31
---

# 採 Empirical Bayes 校準統計與對稱 LightGBM 雙軌估計並以時間切分驗證

勝率分析與預測同時保留兩條互補路徑：已知原型對戰與單卡勝率提升採 Empirical Bayes（Beta-Binomial 平滑）搭配 Wilson 95% 信賴區間，解決小樣本極端值校準不良；未見或自製牌組則由基於雙方真實 20 張 `Submitted Decklist`（對齊至 `Card` 粒度）與屬性弱點交互特徵訓練的 LightGBM 模型估計，推論時採對稱平均 `(P(A, B) + 1 - P(B, A)) / 2` 維持反對稱並輸出 SHAP 歸因。所有模型評估改採依賽事日期的 Time-based Split。

## Considered Options

- **純統計模型（移除 ML）**：解釋性高且無模型維運成本，但無法對資料外自製牌組依卡片內容給出估計。
- **深度學習（Card Embedding + PyTorch Siamese Network）**：在數萬場對局規模下易過擬合、不符 DA／DE 職缺重心且拉高免費部署門檻。
- **維持既有線性差值 `LogisticRegression(f_a - f_b)`**：數學上僅能表達線性遞移強弱排序，無法捕捉屬性相剋與原型間的非遞移對局關係。

## Consequences

- 每個對戰與單卡提升指標都具備樣本數與信賴區間校準，不再因小樣本 0%／100% 造成嚴重 log-loss 懲罰。
- 訓練與評估流程需嚴格維護時間切分（禁止跨場隨機切分）並固定紀錄 AUC、Log-loss 與 Brier Score 基準演進。
