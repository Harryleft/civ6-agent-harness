# 08 冰封王座 ｜ 实机核验

[关卡规则](../../../08-冰封王座.md) · [原始存档](../ai_challenge_08_egypt_ice_deity_t1.Civ6Save) · [制图全景](../../../地图/08-全图.svg) · [制图脚本](../../../地图/03-10-制图/S1Cast/S1Cast.lua)

## 开局与实测

沿海冻土地块能原地建城，邻格有鱼、森林丘陵和积雪。初始可见支流，主河谷 (32,33) 未揭示。近岸渔场可沿无冰水道进入外海。测试分支只移动开拓者。沿 x=32 向南依次走到 y=37、36、35、34、33，共 5 次移动，T3 抵达河边，尚余 1 点移动力，游戏确认可建城。更近的支流也能提供淡水，五步是到主河谷的实测路线。

[测试分支回读](travel8.txt)

## 版本与存档

- macOS Steam · 风云变幻 · 神级 · 标准速度 · 小型 74 × 46 · 灾害 2 · T1。详见[游戏设置与版本](settings.tsv)和[重载时启用内容](mods.tsv)。
- 地图种子 20260308，游戏同步种子 20260408。仅凭种子不能还原手工调整。
- 文件为 `ai_challenge_08_egypt_ice_deity_t1.Civ6Save`，共 634,127 字节。SHA-256 为 `889b5d9c60ea0afb9e26c15a6dff0e00d3818bc21b4f53d258ba5b58cf4c778a`。
- 制图模组移出后，从主菜单加载原件。对照保存前和重载后的[初始单位](audit.tsv)、[设置](settings.tsv)、[地块](tiles.tsv)，三份原生查询输出逐字节一致。[指纹与登记记录](checks.json) · [重载时的玩家信息和初始视野](auditExtra.tsv)。
- 仅核对已列出的初始状态和机制。试玩分支的操作不写回原件。未验证三套完整开局或通关难度。

## 实际席位

| ID | 领袖或城邦 | 起始格 | 城市数 | 单位数 |
|---|---|---|---|---|
| 0 | LEADER_CLEOPATRA | (32,38) | 0 | 2 |
| 1 | LEADER_PETER_GREAT | (18,37) | 0 | 6 |
| 2 | LEADER_LAURIER | (46,38) | 0 | 6 |
| 3 | LEADER_JAYAVARMAN | (32,23) | 0 | 6 |
| 4 | LEADER_HARDRADA | (60,34) | 0 | 6 |
| 5 | LEADER_PEDRO | (19,18) | 0 | 6 |
| 6 | LEADER_MINOR_CIV_ANTANANARIVO | (7,12) | 0 | 6 |
| 7 | LEADER_MINOR_CIV_SAMARKAND | (9,26) | 0 | 6 |
| 8 | LEADER_MINOR_CIV_MEXICO_CITY | (11,35) | 0 | 6 |
| 9 | LEADER_MINOR_CIV_MOHENJO_DARO | (18,10) | 0 | 6 |
| 10 | LEADER_MINOR_CIV_TARUGA | (42,29) | 0 | 6 |
| 11 | LEADER_MINOR_CIV_LAHORE | (44,9) | 0 | 6 |
| 12 | LEADER_MINOR_CIV_FEZ | (59,9) | 0 | 6 |
| 13 | LEADER_MINOR_CIV_PRESLAV | (68,28) | 0 | 6 |
| 14 | LEADER_MINOR_CIV_WOLIN | (68,15) | 0 | 6 |
