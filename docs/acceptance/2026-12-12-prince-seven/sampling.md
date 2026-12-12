# 七领袖王子难度抽样记录

本机 2026-12-12 抽样。规则集为 `RULESET_EXPANSION_2`（风云变幻），玩家难度为 `DIFFICULTY_PRINCE`（王子）。此表记录预选配置，实际进局后的领袖、地图和难度另由实机读回确认。

|次序|领袖与标识|地图与脚本|可观察的领袖机制|
|---|---|---|---|
|1|蒙特祖玛 · `LEADER_MONTEZUMA`|分裂碎片 · `Splintered_Fractal.lua`|新改良的不同奢侈资源对军事单位战斗力的影响|
|2|帕查库特克 · `LEADER_PACHACUTI`|小型大陆 · `Small_Continents.lua`|起点城市山脉对国内商路食物收益的影响|
|3|哈拉尔德·哈德拉达（北境王） · `LEADER_HARDRADA`|盘古大陆 · `Pangaea.lua`|维京长船与近战海军的海岸扫荡|
|4|凯瑟琳·德·美第奇（黑王后） · `LEADER_CATHERINE_DE_MEDICI`|特拉 · `Terra.lua`|城堡科技授予的间谍及其初始晋升|
|5|德川家康 · `LEADER_TOKUGAWA`|原始 · `Primordial.lua`|目的地特色区域数量与国内商路收益|
|6|狄奥多拉 · `LEADER_THEODORA`|群岛 · `Archipelago_XP2.lua`|农场相邻时圣地信仰与文化产出|
|7|居鲁士 · `LEADER_CYRUS`|大陆 · `Continents.lua`|突袭战争后的移动力加成与到期|

## 候选范围与游玩证据

Steam 游戏目录下 `Civ6.app/Contents/Assets` 为 ASSETS。用户游戏目录位于 `~/Library/Application Support/Sid Meier's Civilization VI`。其下的 `Sid Meier's Civilization VI` 为 PROFILE，`Firaxis Games/Sid Meier's Civilization VI` 为 CONFIG。项目日志位于 `~/.civ6-mcp`。

- ASSETS 中 76 个领袖标识含不同文明和人格版本。CONFIG/Mods.sqlite 当前默认模组组有 38 个启用条目，凯撒 DLC 未列入该组。CONFIG/Cache/DebugConfiguration.sqlite 反映最近一次载入的配置，在风云变幻域仅有 46 项。安装文件与当前对局的缓存应分别统计。
- PROFILE/HallofFame.sqlite 中有 20 局。按 `GamePlayers.IsLocal=1 AND IsAI=0 AND IsMajor=1` 统计，吉尔伽美什 15 局，秦始皇 4 局，克里斯蒂娜 1 局。PROFILE/GameSummary 另有 4 个对局摘要。
- 项目日志 `diary_*.jsonl` 中的 `is_agent=true` 行能确认玩家曾使用维多利亚、法兰西的埃莉诺和吉尔伽美什。PROFILE/Saves 的 922 个存档，文件头首个领袖标识均为秦始皇或吉尔伽美什；项目日志目录下 `save-archive` 的 14 个存档另出现汉谟拉比。文件头也含对手和可选领袖列表，没有把全表当作曾使用的领袖。项目的 `docs/save-file-format.md` 提及旃陀罗笈多存档，本轮保守排除。
- 移除上述历史人物全部版本及启用组缺失的凯撒后，共有 65 个候选。可能有人玩过已删除、未同步或从未写入记录的对局，因此“未用过”限于本机现存证据。地图选自两个有效域，保留独立的常规程序生成脚本，过滤固定世界地图、编辑器以及会再次随机选图的 Shuffle。

## 复算

在安装地点运行以下 Python 3 脚本。ASSETS 和 CONFIG 对应上面的本机目录，可替换为实际路径。领袖和地图列表均先按标识排序，使用同一伪随机数生成器，两次分别无放回抽七项。

```python
from pathlib import Path
import random
import sqlite3
import xml.etree.ElementTree as ET

name = "Sid Meier's Civilization VI"
support = Path.home() / "Library/Application Support"
assets = support / "Steam/steamapps/common" / name / "Civ6.app/Contents/Assets"
config = support / name / "Firaxis Games" / name
database = config / "Cache/DebugConfiguration.sqlite"
leaders = set()
for source in assets.rglob("*.xml"):
    if "ConfigData" not in source.name and "Players" not in source.name:
        continue
    try:
        tree = ET.parse(source)
    except ET.ParseError:
        continue
    for row in tree.findall(".//Players/Row"):
        if (row.get("Domain") == "Players:Expansion2_Players"
                and row.get("HumanPlayable", "1") != "0" and row.get("LeaderType")):
            leaders.add(row.get("LeaderType"))

excluded = {
    "LEADER_JULIUS_CAESAR", "LEADER_GILGAMESH", "LEADER_QIN", "LEADER_QIN_ALT",
    "LEADER_KRISTINA", "LEADER_ELEANOR_ENGLAND", "LEADER_ELEANOR_FRANCE",
    "LEADER_VICTORIA", "LEADER_VICTORIA_ALT", "LEADER_HAMMURABI", "LEADER_CHANDRAGUPTA",
}
with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as db:
    rows = db.execute("SELECT DISTINCT File FROM Maps "
                      "WHERE Domain IN ('StandardMaps','Maps:Expansion2Maps')")
    maps = sorted(file for (file,) in rows if "/" not in file
                  and file.endswith(".lua") and file not in {"Shuffle.lua", "WorldBuilderMap.lua"})
candidates = sorted(leaders - excluded)
assert (len(leaders), len(candidates), len(maps)) == (76, 65, 14)
rng = random.Random(20261212)
print(*zip(rng.sample(candidates, 7), rng.sample(maps, 7)), sep="\n")
```

## 本机开局时的资料片资格

风云变幻的原生主菜单有带规则域的候选项。仅调用玩家配置的 `SetLeaderTypeName` 会跳过其辅助字段。狄奥多拉第一次开局时主菜单能显示名字，但 GameCore 日志先读到该名字，随后将玩家 0 的文明和领袖解析为空。保留文件和回执后，重新使用本机原版 `MainMenu.lua` 与 `PlayerSetupLogic.lua` 的参数流程。该问题属于本轮测试操作，未计入原项目缺陷。

1. 在原生主菜单设定规则集、难度、时代、地图和种子，从 `BuildHeadlessGameSetup()`、`RebuildPlayerParameters(true)`、`GameSetup_RefreshParameters()` 取得当前规则的有效候选。
2. 从 `GetPlayerParameters(0).Parameters.PlayerLeader.Values` 选中指定标识且 `Invalid` 不为真的原条目。按高级设置界面的实现调用 `SetParameterValue(parameter, candidate)` 后刷新。狄奥多拉复选时，游戏读回两个域均为 `Players:Expansion2_Players`，`LEADER_VALUES` 中也包含该标识。
3. 读回玩家难度、地图和种子，释放参数控件，使用游戏正常的 `Network.HostGame` 开局。进入世界后单独取得本地玩家、文明、领袖和回合。该步骤也检验配置界面与实际运行规则是否一致。

## 七局受信开局存档

抽样依据取自首次开局前的本机记录。本轮新增存档和对局日志属于测试证据；已删除、未同步或仅在其他设备游玩的历史仍未知。

下表列出 `PROFILE/Saves/Single` 中的原件。逐文件重新计算 SHA-256，并读出存档头的原生回合，与本机 `~/.civ6-mcp/checkpoints/originals.sqlite3` 的七条登记逐项一致。文明、游戏种子与回合亦可对照[实机开局记录](live.md)。

| 开局文件名 | 登记文明 | 游戏种子 | 原生回合 | 实物 SHA-256 |
| --- | --- | ---: | ---: | --- |
| `PrinceSeven_01_Montezuma_T001.Civ6Save` | `aztec` | -901826048 | 1 | `595671b87a3ddc9de92a339427ca16943a7dce22ef591c2c558f246fd1619f6e` |
| `PrinceSeven_02_Pachacuti_T128.Civ6Save` | `inca` | 1348173952 | 128 | `314061ee7e85da2e5049d5b8c96e4af3b960b4fe0cdce36dc149368e4b2b8743` |
| `PrinceSeven_03_Hardrada_T040.Civ6Save` | `norway` | 413206656 | 40 | `a5d9e385927d4b1735ddfd6b23454a99cb52d2cae3c3d2c1f4a063a57fe426ad` |
| `PrinceSeven_04_Catherine_T098.Civ6Save` | `france` | 1883206656 | 98 | `289681f582c5b98f7b1c895d983cc05a528993f610ed5fde62e9a9edc15bdb18` |
| `PrinceSeven_05_Tokugawa_T158.Civ6Save` | `japan` | -1376727936 | 158 | `82c65833754d2f1cc9bd8d23b387743bf29a4a283c365124d4d848388cb56a88` |
| `PrinceSeven_06_Theodora_T183.Civ6Save` | `byzantium` | -511695232 | 183 | `0eb0dffe79a3845cfe0cf3f5b00d1f4437531a987eb6bdf1ca89319c58e204ca` |
| `PrinceSeven_07_Cyrus_T208.Civ6Save` | `persia` | 1428304768 | 208 | `a0a44fa7d1eebdcefd84ee0eceb4f6ac876201c095724d707ee1524d1558e97e` |
