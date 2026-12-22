# 如何判断规划器让《文明 VI》更容易赢

建议把目标定为在相同模型、规则、开局分布和每局计算预算下，最大化最终获胜概率。优先比较能否在关键时点改变计划。局部搜索可对给定候选、约束和评分求出最优解，整局胜率需要另做对照。

## 哪些证据直接来自《文明 VI》

[CivBench v2，第 6 节](https://arxiv.org/html/2609.02459v2) 分析了 23 场有效对局。20 场能通过胜利进度察觉风险的败局中，8 场在终局前 20 回合没有查询该信息。作者没有证明多查就能翻盘。论文还追踪了模型在 10 回合内兑现计划的情况，部分执行计半分。

[本项目的联合读取](../../../src/civ_mcp/decision.py) 默认包含胜利进度。应检查模型有没有据此行动。例如对手临近胜利时，记录我方原计划何时生效、有哪些更快的替代方案、实际是否改产。若继续原计划，记录原因及下次复查条件。计划被新证据推翻和忘记执行应分别统计。

[埃及实机记录](../../acceptance/2026-12-12-advanced-seven/fast-testing.md) 中，T235 一城训练间谍使另一城失去同名候选，T246 购地使四城可用金币购买的报价从 9 份归零。因此，保留队列可以减少例行重选，但共享名额、余额或胜利期限改变时，必须允许重新考虑已有计划。

## 哪些方法值得迁移

- [SAGA 表 2](https://arxiv.org/html/2606.29932v4) 在固定地图、每种配置 10 局的对照中，移除按需查询工具后，平均分从 60.7 降至 30.9，平均输出却从 10.9 万降至 8.8 万 token。其环境 [CivRealm](https://github.com/bigai-ai/civrealm) 基于 Freeciv-web。这组数据提示要同时测成本和决策质量，不能换算成本项目胜率。
- [Sampled MuZero](https://proceedings.mlr.press/v139/hubert21a.html) 在围棋和连续控制环境中研究抽样候选。可试验给常规计划留出少量竞争方案，包括不花钱、延迟一回合以及主动换产。在能穷举的小局面检查抽样漏掉了多少收益。
- [POMCP 第 3 至 4 节](https://proceedings.neurips.cc/paper_files/paper/2010/file/edfbe1afcf9246bb0d40eb4d8027d90f-Paper.pdf) 用模拟器抽取未来状态、观测和奖励。定理 1 讨论 PO-UCT 在相应假设下的渐近收敛。历史回执只记录走过的路径，无法直接回答未选动作的后果。建议先用留出局面校验局部预测误差，再决定是否增加搜索深度。

## 如何检验

先在小规模离线问题上用穷举核对解的可行性和最优值。再按整局留出开局，等预算配对比较现有策略、只处理必选项、遇到战略变化允许主动改动三组。每局只使用当时可见信息，预先固定超时处理方式。报告配对胜率差及按开局估计的置信区间，并列出超时、未完局和成本。同局多份回执只用于定位问题，不能充当多局胜负样本。

## OpenAI 与 Anthropic 的数学成果，哪些假设能用

查阅了 [OpenAI 数学目录](https://github.com/openai/math/blob/main/overview.tex)、[Ten Proofs](https://github.com/openai/ten-proofs) 和 [Anthropic Formal Math](https://github.com/anthropics/formal-math)。以下结论按作者公开稿表述。本次没有重新验证这些大型项目的全套证明。

| 原始成果 | 适用范围 | 本研究采用的思路与限制 |
|---|---|---|
| [OpenAI 第 104 项，随机平均收益博弈，2026-10-05，§1.1](https://github.com/openai/math/blob/main/preprints/Turn-Based-Stochastic-Mean-Payoff-Games-in-Deterministic-Quasipolynomial-Time-October-5-2026/stochastic-mean-payoff-games.pdf) | 显式有限图上的双方与随机节点，转移概率已给定，判定长期平均收益期望是否非负，复杂度按完整输入长度计算。 | 可以把“达到胜利门槛吗”独立为判定问题。完整图的编码长度可能已巨大，战争迷雾下甚至不知道当前节点，不能把该复杂度套到一份存档上。本研究直接对有限截止期推导。 |
| [OpenAI 第 124 项，三机排程，2026-09-24，§1](https://github.com/openai/math/blob/main/preprints/A-polynomial-time-algorithm-for-three-machine-unit-job-scheduling-September-24-2026/paper.pdf) | 三台同构机器、单位工期、任意前置关系，构造最短完工排程。论文对时间区间做有界描述再动态规划。 | 检查跨过时间边界后哪些量仍影响结果。科技示例在固定增速假设下只需已走距离和剩余有效增量。不同城市产能、工期、溢出与资源竞争破坏原定理前提。 |
| [Anthropic，3-SAT 与计数的算法及 Lean 证明](https://github.com/anthropics/formal-math/tree/main/eth) | 研究固定宽度合取范式下的渐近复杂度。作者明确不据此主张实用求解性能。 | 能编码为逻辑约束不等于需要通用 SAT 求解器。该议会样本只有 597 个可行分配，直接枚举作为独立检查更简单。借鉴其分开列明定理、假设和实现验证范围的做法。 |

这三项没有给出《文明 VI》的通用最优策略。本研究中的门槛半径、航程不等式和信号临界值均由本地样本的限定模型推导，未移植论文算法。
