# Civ6 Agent Harness

**简体中文** · [English](README.en.md)

[![Deity · 5 Wins](https://img.shields.io/badge/Deity-5_Wins-B88628)](#已跑过的-ai-对局)
[![Platform · macOS | Windows](https://img.shields.io/badge/Platform-macOS_%7C_Windows-43546A)](docs/installation.md#游戏配置)
[![Python · 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](pyproject.toml)
[![License · MIT](https://img.shields.io/badge/License-MIT-2E8555)](LICENSE)
[![CI](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml)

**让 AI 自己玩《文明 6》，而且能赢神级难度。**

第一座城建在哪儿？先研究什么科技？邻居突然宣战了怎么办？这些都由 AI 自己拿主意。

[![《文明 VI》结算画面，苏美尔帝国取得外交胜利](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/t243-diplomatic-victory-reproduced.jpg)](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/README.md)

*第 243 回合，吉尔伽美什靠 4 座城拿到 20 点外交胜利点，赢下神级对局。*

## 绝境挑战 · 第一季

**如果秦始皇出生的岛只有一格陆地，他能赢下神级对局吗？** 第二关「孤岛求生」把开拓者和勇士放在同一格平原丘陵上。四周有鱼、有鲸鱼，却找不到第二处能建城的地方。

[下载十关存档包](https://github.com/Harryleft/civ6-agent-harness/releases/download/v1.3.0/season-1-saves.zip) · [无剧透规则](绝境挑战/第一季/00-基础规则.md) · [选关与地图，含剧透](绝境挑战/第一季/README.md)

**第一季禁用外交胜利。** 通关只认科技、文化、统治、宗教或分数胜利。旧档可能仍开启外交胜利，历史战报按当时规则保留。

前九关从第 1 回合开始。第十关从第 267 回合接手一个陷入危机的罗马帝国。解压后，将选定的 `.Civ6Save` 复制到游戏单人存档目录，在《风云变幻》中载入。给 AI 做盲测时，只提供公开规则、关卡编号、指定存档和工具预算说明。

<details>
<summary>第二关旧赛规首挑结果与战报（含剧透）</summary>

秦始皇只建了两座城。第 304 回合，中国还以 17 比 18 落后葡萄牙。最后一次世界议会，三项决议全部投中。第 305 回合，中国以 20 比 16 赢得外交胜利，并达成隐藏成就「第二故乡」。

[![西安与周围的海域](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/西安.jpg)](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md)

[阅读战报](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md) · [逐回合数据](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/回合记录.tsv) · [核对特殊成就](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/第二故乡.md)

</details>

## 快速开始

在 Windows 或 macOS 上准备好 Steam 版《文明 VI：风云变幻》、Python 3.12+ 和 uv。首次运行需要启用 FireTuner，具体步骤见[安装与连接](docs/installation.md)。

把下面这段话复制给能在本机运行命令的 Codex、Claude Code 或 DeepSeek Harness。

```text
请在我的电脑上运行 Civ6 Agent Harness。
https://github.com/Harryleft/civ6-agent-harness

已有项目就复用，否则先克隆仓库。阅读 AGENTS.md，按安装指南检查配置并连接游戏。
如果已有对局，先告诉我当前局势，等我决定是否继续。
如果还没开局，让我选一张苏美尔地图，从第 1 回合开始玩：
1. 盘古大陆，极小，不朽难度（benchmark_turn_1）
2. 四叶草，极小，神级难度（benchmark_gold_tun_1）

开局后，先告诉我你打算在哪儿建第一座城，为什么选那里。
```

想试试截图里的开局？选 **2**。你也可以直接查看[基准存档说明](fixtures/saves/README.md)。

用 `uv run --locked civ6 debug --offline` 离线查看[命令指南](docs/cli.md)。排产、区域购买与维修见[城市状态图](docs/cli/cities.md)。单位行动的前提与结果见[回执说明](docs/cli/units.md)和[状态图册](docs/units/README.md)。

## 已跑过的 AI 对局

下面是 7 场胜局，其中 5 场是神级难度。点击胜利方式查看战报。

| 胜利方式 | 回合 | 难度 | 文明与领袖 | 地图 | 模型 |
| --- | ---: | --- | --- | --- | --- |
| [外交胜利](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md) | 305 | 神级 | 中国 · 秦始皇 | 孤岛求生，小型 | Codex 独立会话 |
| [外交胜利](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/README.md) | 243 | 神级 | 苏美尔 · 吉尔伽美什 | 四叶草，极小 | GPT 6.1-sol |
| [科技胜利](games/2026-10-22-gold-v2/README.md) | 224 | 神级 | 中国 · 秦始皇 | 真实开局，12 个文明 | GPT 6.1-sol |
| [征服胜利](games/2026-10-25-clover-faith/README.md) | 237 | 神级 | 苏美尔 · 吉尔伽美什 | 四叶草，极小 | GPT 6.1-sol |
| [外交胜利](games/2026-11-28-qin-mountains/runs/2026-12-01-live/reports/victory.md) | 367 | 神级 | 中国 · 秦始皇 | 泰拉，小型，六山封城 | GPT 6.2-sol |
| [科技胜利](games/benchmark-sumeria-719665280/runs/2026-10-18-t233/README.md) | 233 | 不朽 | 苏美尔 · 吉尔伽美什 | 盘古大陆，极小 | GPT 6.1-sol |
| [科技胜利（双宇航中心）](games/benchmark-sumeria-719665280/runs/2026-11-30-refactor-live/reports/victory.md) | 222 | 不朽 | 苏美尔 · 吉尔伽美什 | 盘古大陆，极小 | GPT 6.2-sol |

## 运行可靠性与验证

遇到动作超时，先用 `pending` 查原请求，避免重复执行。运行时会核对 SQLite 中的回执，并用随包提供的查询逻辑复核外部知识库结果。

2026 年 12 月 26 日的[运行时核验](docs/specs/runtime-system/report.html)覆盖 [227 条规约](docs/specs/runtime-system/obligations.csv)的入口判断及部分操作路径。581 条 Lean 定理通过公理依赖检查，完整实现等价证明为 **0/227**。
