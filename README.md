# Civ6 Agent Harness

**简体中文** · [English](README.en.md)

[![Deity · 4 Wins](https://img.shields.io/badge/Deity-4_Wins-B88628)](#已跑过的-ai-对局)
[![Platform · macOS | Windows](https://img.shields.io/badge/Platform-macOS_%7C_Windows-43546A)](docs/installation.md#游戏配置)
[![Python · 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](pyproject.toml)
[![License · MIT](https://img.shields.io/badge/License-MIT-2E8555)](LICENSE)
[![CI](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml)

**让 AI 自己玩《文明 6》，而且能赢神级难度。**

第一座城建在哪儿？先研究什么科技？邻居突然宣战了怎么办？这些都由 AI 自己拿主意。

[![《文明 VI》结算画面，苏美尔帝国取得外交胜利](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/t243-diplomatic-victory-reproduced.jpg)](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/README.md)

*第 243 回合，吉尔伽美什靠 4 座城拿到 20 点外交胜利点，赢下神级对局。*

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

## 已跑过的 AI 对局

下面是 6 场胜局，其中 4 场是神级难度。点击胜利方式查看战报。

| 胜利方式 | 回合 | 难度 | 文明与领袖 | 地图 | 模型 |
| --- | ---: | --- | --- | --- | --- |
| [外交胜利](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/README.md) | 243 | 神级 | 苏美尔 · 吉尔伽美什 | 四叶草，极小 | GPT 6.1-sol |
| [科技胜利](games/2026-10-22-gold-v2/README.md) | 224 | 神级 | 中国 · 秦始皇 | 真实开局，12 个文明 | GPT 6.1-sol |
| [征服胜利](games/2026-10-25-clover-faith/README.md) | 237 | 神级 | 苏美尔 · 吉尔伽美什 | 四叶草，极小 | GPT 6.1-sol |
| [外交胜利](games/2026-11-28-qin-mountains/runs/2026-12-01-live/reports/victory.md) | 367 | 神级 | 中国 · 秦始皇 | 泰拉，小型，六山封城 | GPT 6.2-sol |
| [科技胜利](games/benchmark-sumeria-719665280/runs/2026-10-18-t233/README.md) | 233 | 不朽 | 苏美尔 · 吉尔伽美什 | 盘古大陆，极小 | GPT 6.1-sol |
| [科技胜利（双宇航中心）](games/benchmark-sumeria-719665280/runs/2026-11-30-refactor-live/reports/victory.md) | 222 | 不朽 | 苏美尔 · 吉尔伽美什 | 盘古大陆，极小 | GPT 6.2-sol |
