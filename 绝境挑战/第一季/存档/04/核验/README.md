# 04 温泉关 ｜ 实机核验

[关卡规则](../../../04-温泉关.md) · [原始存档](../ai_challenge_04_greece_pass_deity_t1.Civ6Save) · [制图全景](../../../地图/04-全图.svg) · [制图脚本](../../../地图/03-10-制图/S1Cast/S1Cast.lua)

## 开局与实测

南北通道为 (33,17)、(33,18)。在全图逐格查找路径，分别封闭任意一格，起点能走到的区域缩至 109 或 110 格，无法接触北方任一文明。南口 (33,16)、(34,16) 均为可进入的丘陵，紧邻入口。北口外一格到马其顿 7 格。狄多所在的海岸与盆地南岸连通。测试分支在两处分别生成弓箭手，在通道两格各放一名敌方勇士。[原生射击检查](firing.tsv)返回四组目标均可射击。海路已通过地块连通性检查，未模拟敌军登陆。

## 版本与存档

- macOS Steam · 风云变幻 · 神级 · 标准速度 · 小型 74 × 46 · 灾害 2 · T1。详见[游戏设置与版本](settings.tsv)和[重载时启用内容](mods.tsv)。
- 地图种子 20260304，游戏同步种子 20260404。仅凭种子不能还原手工调整。
- 文件为 `ai_challenge_04_greece_pass_deity_t1.Civ6Save`，共 623,190 字节。SHA-256 为 `81a45070bc8f2499a6451d7a0db7a27282992a734eadb834ffb0296392ee9778`。
- 制图模组移出后，从主菜单加载原件。对照保存前和重载后的[初始单位](audit.tsv)、[设置](settings.tsv)、[地块](tiles.tsv)，三份原生查询输出逐字节一致。[指纹与登记记录](checks.json) · [重载时的玩家信息和初始视野](auditExtra.tsv)。
- 仅核对已列出的初始状态和机制。试玩分支的操作不写回原件。未验证三套完整开局或通关难度。

## 实际席位

| ID | 领袖或城邦 | 起始格 | 城市数 | 单位数 |
|---|---|---|---|---|
| 0 | LEADER_GORGO | (33,12) | 0 | 2 |
| 1 | LEADER_ALEXANDER | (33,26) | 0 | 6 |
| 2 | LEADER_CYRUS | (21,26) | 0 | 6 |
| 3 | LEADER_SULEIMAN | (44,33) | 0 | 6 |
| 4 | LEADER_DIDO | (50,21) | 0 | 6 |
| 5 | LEADER_ROBERT_THE_BRUCE | (25,39) | 0 | 6 |
| 6 | LEADER_MINOR_CIV_SAMARKAND | (7,12) | 0 | 6 |
| 7 | LEADER_MINOR_CIV_TARUGA | (9,26) | 0 | 6 |
| 8 | LEADER_MINOR_CIV_BOLOGNA | (11,35) | 0 | 6 |
| 9 | LEADER_MINOR_CIV_NALANDA | (15,20) | 0 | 6 |
| 10 | LEADER_MINOR_CIV_VATICAN_CITY | (41,39) | 0 | 6 |
| 11 | LEADER_MINOR_CIV_AKKAD | (44,9) | 0 | 6 |
| 12 | LEADER_MINOR_CIV_MOHENJO_DARO | (59,9) | 0 | 6 |
| 13 | LEADER_MINOR_CIV_LAHORE | (68,28) | 0 | 6 |
| 14 | LEADER_MINOR_CIV_NAN_MADOL | (68,15) | 0 | 6 |
