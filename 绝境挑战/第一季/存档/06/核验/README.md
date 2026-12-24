# 06 逃离天堂 ｜ 实机核验

[关卡规则](../../../06-逃离天堂.md) · [原始存档](../ai_challenge_06_qin_valley_deity_t1.Civ6Save) · [制图全景](../../../地图/06-全图.svg) · [制图脚本](../../../地图/03-10-制图/S1Cast/S1Cast.lua)

## 开局与实测

封闭 (32,22) 后，山谷内只有首都和相邻六格，容不下第二城。谷内有石膏、水银、小麦和牛。西侧临河枢纽 (29,24) 距起点 5 格，最短陆路 6 步，罗马到该点 8 步。首版东湾与外海隔断，正式版已打通 (38,25) 通往外海的水道。实际抢地和奇观完工时点需随对局记录。重载后在测试分支原地建城，补齐制陶、灌溉和采矿。游戏返回三个[空中花园候选](wonder.txt)，其中 (32,21) 属于本城，且没有额外移除地貌提示。

## 版本与存档

- macOS Steam · 风云变幻 · 神级 · 标准速度 · 小型 74 × 46 · 灾害 2 · T1。详见[游戏设置与版本](settings.tsv)和[重载时启用内容](mods.tsv)。
- 地图种子 20260306，游戏同步种子 20260406。仅凭种子不能还原手工调整。
- 文件为 `ai_challenge_06_qin_valley_deity_t1.Civ6Save`，共 630,776 字节。SHA-256 为 `8128151e74a7fae6a2add1e1201e7e5437a474b28a8c5da0318126b96f9d5cc3`。
- 制图模组移出后，从主菜单加载原件。对照保存前和重载后的[初始单位](audit.tsv)、[设置](settings.tsv)、[地块](tiles.tsv)，三份原生查询输出逐字节一致。[指纹与登记记录](checks.json) · [重载时的玩家信息和初始视野](auditExtra.tsv)。
- 仅核对已列出的初始状态和机制。试玩分支的操作不写回原件。未验证三套完整开局或通关难度。

## 实际席位

| ID | 领袖或城邦 | 起始格 | 城市数 | 单位数 |
|---|---|---|---|---|
| 0 | LEADER_QIN | (32,20) | 0 | 2 |
| 1 | LEADER_TRAJAN | (21,24) | 0 | 6 |
| 2 | LEADER_ELEANOR_FRANCE | (22,35) | 0 | 6 |
| 3 | LEADER_RAMSES | (34,9) | 0 | 6 |
| 4 | LEADER_WILHELMINA | (43,24) | 0 | 6 |
| 5 | LEADER_SEONDEOK | (61,18) | 0 | 6 |
| 6 | LEADER_MINOR_CIV_KUMASI | (7,12) | 0 | 6 |
| 7 | LEADER_MINOR_CIV_CHINGUETTI | (9,26) | 0 | 6 |
| 8 | LEADER_MINOR_CIV_CARDIFF | (11,35) | 0 | 6 |
| 9 | LEADER_MINOR_CIV_BOLOGNA | (18,10) | 0 | 6 |
| 10 | LEADER_MINOR_CIV_AUCKLAND | (41,39) | 0 | 6 |
| 11 | LEADER_MINOR_CIV_NAZCA | (44,9) | 0 | 6 |
| 12 | LEADER_MINOR_CIV_ARMAGH | (59,9) | 0 | 6 |
| 13 | LEADER_MINOR_CIV_SAMARKAND | (68,28) | 0 | 6 |
| 14 | LEADER_MINOR_CIV_LA_VENTA | (68,15) | 0 | 6 |
