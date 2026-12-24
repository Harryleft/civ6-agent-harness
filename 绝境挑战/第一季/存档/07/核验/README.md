# 07 四面楚歌 ｜ 实机核验

[关卡规则](../../../07-四面楚歌.md) · [原始存档](../ai_challenge_07_qin_siege_deity_t1.Civ6Save) · [制图全景](../../../地图/07-全图.svg) · [制图脚本](../../../地图/03-10-制图/S1Cast/S1Cast.lua)

## 开局与实测

北、东、西、南四家距起点分别为 10、10、13、13 格，最短可走陆路步数相同。排除距起点三格以内的所有地块后，四方仍在同一可通行陆块上。马场位于 (37,27)、(38,26)，铁矿位于 (25,15)、(26,16)。战略资源位置只供制图验收使用。未强制宣战。

## 版本与存档

- macOS Steam · 风云变幻 · 神级 · 标准速度 · 小型 74 × 46 · 灾害 2 · T1。详见[游戏设置与版本](settings.tsv)和[重载时启用内容](mods.tsv)。
- 地图种子 20260307，游戏同步种子 20260407。仅凭种子不能还原手工调整。
- 文件为 `ai_challenge_07_qin_siege_deity_t1.Civ6Save`，共 625,664 字节。SHA-256 为 `98b8609d9da6b0a49f34a39591567ffeedc5e06357e892847331b655e9bddac7`。
- 制图模组移出后，从主菜单加载原件。对照保存前和重载后的[初始单位](audit.tsv)、[设置](settings.tsv)、[地块](tiles.tsv)，三份原生查询输出逐字节一致。[指纹与登记记录](checks.json) · [重载时的玩家信息和初始视野](auditExtra.tsv)。
- 仅核对已列出的初始状态和机制。试玩分支的操作不写回原件。未验证三套完整开局或通关难度。

## 实际席位

| ID | 领袖或城邦 | 起始格 | 城市数 | 单位数 |
|---|---|---|---|---|
| 0 | LEADER_QIN | (32,22) | 0 | 2 |
| 1 | LEADER_GENGHIS_KHAN | (32,32) | 0 | 6 |
| 2 | LEADER_TOMYRIS | (42,22) | 0 | 6 |
| 3 | LEADER_ALEXANDER | (19,22) | 0 | 6 |
| 4 | LEADER_SHAKA | (32,9) | 0 | 6 |
| 5 | LEADER_LAURIER | (60,38) | 0 | 6 |
| 6 | LEADER_MINOR_CIV_SINGAPORE | (7,12) | 0 | 6 |
| 7 | LEADER_MINOR_CIV_ARMAGH | (9,26) | 0 | 6 |
| 8 | LEADER_MINOR_CIV_FEZ | (11,35) | 0 | 6 |
| 9 | LEADER_MINOR_CIV_ANTANANARIVO | (18,10) | 0 | 6 |
| 10 | LEADER_MINOR_CIV_KABUL | (41,39) | 0 | 6 |
| 11 | LEADER_MINOR_CIV_PRESLAV | (44,9) | 0 | 6 |
| 12 | LEADER_MINOR_CIV_BABYLON | (59,9) | 0 | 6 |
| 13 | LEADER_MINOR_CIV_CARDIFF | (68,28) | 0 | 6 |
| 14 | LEADER_MINOR_CIV_KUMASI | (68,15) | 0 | 6 |
