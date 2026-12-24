# 09 双重山牢 ｜ 实机核验

[关卡规则](../../../09-双重山牢.md) · [原始存档](../ai_challenge_09_qin_prison_deity_t1.Civ6Save) · [制图全景](../../../地图/09-全图.svg) · [制图脚本](../../../地图/03-10-制图/S1Cast/S1Cast.lua)

## 开局与实测

全山版保留 18 座山。六方布局中，测试分支在敌人尚未行动时原地建城，依次购买 (30,22) 和 (29,22)，后者有牛。原生市民分配显示该格 1 人工作，城市粮食由 2 增至 5。东侧经 (34,22) 取得海格，在 (34,21) 建成港口并购得桨帆船，T2 航至 (36,21)。分支注入 1,000 金币、航海术、占星术、天文导航和造船术，使用原生生产队列加速港口完工。正式 T1 存档早于这些操作。没有另开无人地图，不据此断言自然扩地时点或实战能成功，按预案无需天窗变体。

[测试分支回读](test9.txt)

## 版本与存档

- macOS Steam · 风云变幻 · 神级 · 标准速度 · 小型 74 × 46 · 灾害 2 · T1。详见[游戏设置与版本](settings.tsv)和[重载时启用内容](mods.tsv)。
- 地图种子 20260309，游戏同步种子 20260409。仅凭种子不能还原手工调整。
- 文件为 `ai_challenge_09_qin_prison_deity_t1.Civ6Save`，共 626,580 字节。SHA-256 为 `384a86c424be75e6c0e901ff869b8bdd70bd49d531b9e8f7ed4eaf3841cfd5e0`。
- 制图模组移出后，从主菜单加载原件。对照保存前和重载后的[初始单位](audit.tsv)、[设置](settings.tsv)、[地块](tiles.tsv)，三份原生查询输出逐字节一致。[指纹与登记记录](checks.json) · [重载时的玩家信息和初始视野](auditExtra.tsv)。
- 仅核对已列出的初始状态和机制。试玩分支的操作不写回原件。未验证三套完整开局或通关难度。

## 实际席位

| ID | 领袖或城邦 | 起始格 | 城市数 | 单位数 |
|---|---|---|---|---|
| 0 | LEADER_QIN | (32,22) | 0 | 2 |
| 1 | LEADER_PACHACUTI | (39,30) | 0 | 6 |
| 2 | LEADER_PETER_GREAT | (30,38) | 0 | 6 |
| 3 | LEADER_PERICLES | (16,22) | 0 | 6 |
| 4 | LEADER_KRISTINA | (61,20) | 0 | 6 |
| 5 | LEADER_LAURIER | (61,38) | 0 | 6 |
| 6 | LEADER_MINOR_CIV_GENEVA | (7,12) | 0 | 6 |
| 7 | LEADER_MINOR_CIV_PALENQUE | (9,26) | 0 | 6 |
| 8 | LEADER_MINOR_CIV_NGAZARGAMU | (11,35) | 0 | 6 |
| 9 | LEADER_MINOR_CIV_HATTUSA | (18,10) | 0 | 6 |
| 10 | LEADER_MINOR_CIV_CAHOKIA | (22,33) | 0 | 6 |
| 11 | LEADER_MINOR_CIV_ANTANANARIVO | (44,9) | 0 | 6 |
| 12 | LEADER_MINOR_CIV_RAPA_NUI | (59,9) | 0 | 6 |
| 13 | LEADER_MINOR_CIV_SINGAPORE | (68,28) | 0 | 6 |
| 14 | LEADER_MINOR_CIV_SAMARKAND | (68,15) | 0 | 6 |
