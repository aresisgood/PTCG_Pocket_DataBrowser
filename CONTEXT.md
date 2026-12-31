# PTCG Pocket Meta Intelligence

分析 Pokémon TCG Pocket 賽事環境、牌組原型表現與對局勝率的資料平台。

## Language

### 卡牌（Catalog）

**Card Print**：
特定系列與編號對應的實體卡面，包含稀有度、畫師、卡包與卡圖等發行資訊；同一張機能卡可有多張異畫或復刻卡面。
_Avoid_：卡面版本、print variant、card entry

**Card**：
遊戲規則上完全等價的機能卡（相同卡名、屬性、血量、弱點、撤退、特性、招式與效果），是單卡採用率、牌組分類與勝率分析的標準粒度。
_Avoid_：機能卡、卡種、card item

**Card Name**：
牌面上的官方名稱，用於判定 PTCG Pocket「同名卡跨所有機能與卡面合計最多 2 張」的牌組構築上限。
_Avoid_：卡名群組、name group

### 賽事與環境（Competitive Meta）

**Tournament**：
於 Limitless TCG 舉辦的單場 Pokémon TCG Pocket 賽事紀錄，包含舉辦日期、賽制（Format）、參賽人數與階段結構。
_Avoid_：event、competition、比賽

**Eligible Tournament**：
納入標準環境分析的合格賽事——須為標準賽制（排除 `CUSTOM` 等自訂規則）且達競技規模門檻（預設至少 50 名參賽者，並區分 Standard 50–127 人與 Major 128 人以上）。
_Avoid_：valid tournament、大型賽事

**Format Era**：
由官方擴充系列發售日切分的競爭環境區間，每當新卡包推出即開啟新的 Era，避免不同版本的環境統計互相混淆。
_Avoid_：meta period、season、版本期

### 對局與指標（Matches & Metrics）

**Match**：
單場賽事中兩位真實參賽者之間的有效對局（排除輪空與未開打），包含輪次、階段（Swiss 瑞士制／Top Cut 淘汰賽）與勝負或平手結果。
_Avoid_：pairing、game、battle

**Mirror Match**：
雙方屬於同一 Archetype 的內戰對局；計算整體環境強度時預設排除，避免高人氣牌組因大量內戰被拉向 50%。
_Avoid_：內戰、self-match

**Non-Mirror Win Rate**：
排除 Mirror Match 與平手後的純勝負勝率（`wins / (wins + losses)`），作為評估牌組原型與單卡真實強度的主要勝率指標。
_Avoid_：overall win rate、raw win rate

**Draw Rate**：
有效對局中以平手收尾的比例，獨立呈現於勝率指標旁，不與輪空或未開打混為一談。
_Avoid_：tie percentage

### 參賽與牌組原型（Entries & Archetypes）

**Archetype**：
由 Limitless TCG 依核心策略標記的牌組原型分類（例如 *Miraidon ex Magnezone*）；未歸類牌組另標記為未分類。
_Avoid_：deck type、meta deck、主題

**Tournament Entry**：
單一玩家在一場賽事中的參賽紀錄，包含最終名次、戰績、所屬 Archetype 以及該玩家實際提交的個人牌表。
_Avoid_：standing、player row、參賽者

**Submitted Decklist**：
單一 Tournament Entry 實際提交的 20 張牌組內容（對齊至 `Card` 粒度），用於單卡採用率、勝率貢獻分析與模型訓練。
_Avoid_：player deck、raw decklist

**Consensus Decklist**：
於特定 Format Era 內，由同一個 Archetype 全體參賽者的 Submitted Decklist 彙整出的共識組成（含每張 Card 的採用率與平均張數），作為原型展示與牌組分類基準。
_Avoid_：representative decklist、sample decklist
