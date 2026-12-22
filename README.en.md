# Civ6 Agent Harness

[简体中文](README.md) · **English**

[![Deity · 4 Wins](https://img.shields.io/badge/Deity-4_Wins-B88628)](#ai-victories)
[![Platform · macOS | Windows](https://img.shields.io/badge/Platform-macOS_%7C_Windows-43546A)](docs/installation.md#游戏配置)
[![Python · 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](pyproject.toml)
[![License · MIT](https://img.shields.io/badge/License-MIT-2E8555)](LICENSE)
[![CI](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml)

**Let an AI play Civilization VI on its own. It can win on Deity.**

Where should the first city go? What should it research first? What if a neighbor declares war? The AI makes those calls.

[![Civilization VI victory screen showing a Diplomatic Victory for Sumeria](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/t243-diplomatic-victory-reproduced.jpg)](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/README.md)

*On turn 243, Gilgamesh won on Deity with just four cities and 20 Diplomatic Victory Points.*

## Quick start

You'll need the Steam version of Civilization VI: Gathering Storm on Windows or macOS, Python 3.12+, and uv. Enable FireTuner before your first game. [Setup guide (in Chinese)](docs/installation.md)

Paste this prompt into Codex, Claude Code, or DeepSeek Harness with permission to run commands on your computer.

```text
Run Civ6 Agent Harness on my computer.
https://github.com/Harryleft/civ6-agent-harness

Use my existing checkout if you can find it. Otherwise, clone the repository.
Read AGENTS.md and follow docs/installation.md to check my setup and connect to the game.

If a game is in progress, summarize the situation and wait for me to decide whether to continue.
Otherwise, let me pick a map and start on turn 1 as Sumeria.
1. Pangaea, Tiny, Immortal (benchmark_turn_1)
2. Four-Leaf Clover, Tiny, Deity (benchmark_gold_tun_1)

Once the game starts, tell me where you'd settle the first city and why.
```

Want the same start as the game above? Pick **2**. [Starting saves (in Chinese)](fixtures/saves/README.md)

## AI victories

The AI won four of these six games on Deity. Click a victory type to read the game report in Chinese.

| Victory | Turn | Difficulty | Civilization and leader | Map | Model |
| --- | ---: | --- | --- | --- | --- |
| [Diplomatic](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/README.md) | 243 | Deity | Sumeria · Gilgamesh | Four-Leaf Clover, Tiny | GPT 6.1-sol |
| [Science](games/2026-10-22-gold-v2/README.md) | 224 | Deity | China · Qin Shi Huang | Turn 1 start, 12 civilizations | GPT 6.1-sol |
| [Domination](games/2026-10-25-clover-faith/README.md) | 237 | Deity | Sumeria · Gilgamesh | Four-Leaf Clover, Tiny | GPT 6.1-sol |
| [Diplomatic](games/2026-11-28-qin-mountains/runs/2026-12-01-live/reports/victory.md) | 367 | Deity | China · Qin Shi Huang | Terra, Small, six mountains around the capital | GPT 6.2-sol |
| [Science](games/benchmark-sumeria-719665280/runs/2026-10-18-t233/README.md) | 233 | Immortal | Sumeria · Gilgamesh | Pangaea, Tiny | GPT 6.1-sol |
| [Science (two Spaceports)](games/benchmark-sumeria-719665280/runs/2026-11-30-refactor-live/reports/victory.md) | 222 | Immortal | Sumeria · Gilgamesh | Pangaea, Tiny | GPT 6.2-sol |
