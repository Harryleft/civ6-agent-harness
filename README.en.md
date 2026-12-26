# Civ6 Agent Harness

[简体中文](README.md) · **English**

[![Deity · 5 Wins](https://img.shields.io/badge/Deity-5_Wins-B88628)](#ai-victories)
[![Platform · macOS | Windows](https://img.shields.io/badge/Platform-macOS_%7C_Windows-43546A)](docs/installation.md#游戏配置)
[![Python · 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](pyproject.toml)
[![License · MIT](https://img.shields.io/badge/License-MIT-2E8555)](LICENSE)
[![CI](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Harryleft/civ6-agent-harness/actions/workflows/ci.yml)

**Let an AI play Civilization VI on its own. It can win on Deity.**

Where should the first city go? What should it research first? What if a neighbor declares war? The AI makes those calls.

[![Civilization VI victory screen showing a Diplomatic Victory for Sumeria](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/t243-diplomatic-victory-reproduced.jpg)](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/reports/2026-10-21-victory-reproduction/README.md)

*On turn 243, Gilgamesh won on Deity with just four cities and 20 Diplomatic Victory Points.*

## Extreme Starts · Season 1

**Can Qin Shi Huang win on Deity with just one tile of land?** In Level 02, Island Survival, a Settler and a Warrior start on the same Plains Hills tile. There are fish and whales nearby, but nowhere else to settle in coastal waters.

[Download all ten saves](https://github.com/Harryleft/civ6-agent-harness/releases/download/v1.3.0/season-1-saves.zip) · [Spoiler-free rules](绝境挑战/第一季/RULES.en.md) · [Scenario guide and maps in Chinese, with spoilers](绝境挑战/第一季/README.md)

**Diplomatic Victory is disabled for Season 1 scoring.** Only Science, Culture, Domination, Religious and Score victories count. Older saves may still allow a Diplomatic Victory in-game. Earlier reports retain their original results.

Nine games start on turn 1. The tenth puts you in charge of a Roman empire in crisis on turn 267. Extract the ZIP, copy a `.Civ6Save` into your single-player saves folder, and load it in Gathering Storm. For a blind run, give the agent only the rules, level number, selected save, tools and budget.

<details>
<summary>Level 02 first attempt under the previous rules (spoilers)</summary>

Qin founded just two cities. On turn 304, China trailed Portugal 17–18. All three of China's votes matched the final World Congress resolutions. China won a Diplomatic Victory on turn 305, 20–16, and earned the hidden achievement “Second Home.”

[![Xi’an and its coastal waters](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/西安.jpg)](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md)

[Game report in Chinese](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md) · [Turn-by-turn data](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/回合记录.tsv) · [Achievement record](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/第二故乡.md)

</details>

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

Explore commands offline with `uv run --locked civ6 debug --offline`. See the [CLI guide](docs/cli.md), [city queues, repairs and district purchases](docs/cli/cities.md), [unit actions and receipts](docs/cli/units.md) and [unit state diagrams](docs/units/README.md) (in Chinese).

## AI victories

The AI won five of these seven games on Deity. Click a victory type to read the game report in Chinese.

| Victory | Turn | Difficulty | Civilization and leader | Map | Model |
| --- | ---: | --- | --- | --- | --- |
| [Diplomatic](games/2026-12-24-qin-island/runs/2026-12-24-first/reports/首挑战报.md) | 305 | Deity | China · Qin Shi Huang | Island Survival, Small | Independent Codex session |
| [Diplomatic](games/2026-10-19-gold/runs/2026-10-20-windows-full-game-01/README.md) | 243 | Deity | Sumeria · Gilgamesh | Four-Leaf Clover, Tiny | GPT 6.1-sol |
| [Science](games/2026-10-22-gold-v2/README.md) | 224 | Deity | China · Qin Shi Huang | Turn 1 start, 12 civilizations | GPT 6.1-sol |
| [Domination](games/2026-10-25-clover-faith/README.md) | 237 | Deity | Sumeria · Gilgamesh | Four-Leaf Clover, Tiny | GPT 6.1-sol |
| [Diplomatic](games/2026-11-28-qin-mountains/runs/2026-12-01-live/reports/victory.md) | 367 | Deity | China · Qin Shi Huang | Terra, Small, six mountains around the capital | GPT 6.2-sol |
| [Science](games/benchmark-sumeria-719665280/runs/2026-10-18-t233/README.md) | 233 | Immortal | Sumeria · Gilgamesh | Pangaea, Tiny | GPT 6.1-sol |
| [Science (two Spaceports)](games/benchmark-sumeria-719665280/runs/2026-11-30-refactor-live/reports/victory.md) | 222 | Immortal | Sumeria · Gilgamesh | Pangaea, Tiny | GPT 6.2-sol |

## Runtime reliability and verification

If an action times out, inspect the original request with `pending` before trying again. The runtime checks receipts in SQLite and validates external knowledge queries against the bundled query logic.

On December 26, 2026, [runtime verification](docs/specs/runtime-system/report.html) covered entry conditions for [227 contracts](docs/specs/runtime-system/obligations.csv) and selected operation paths. Axiom dependency checks passed for 581 Lean theorems. Full implementation equivalence remains at **0/227**.
