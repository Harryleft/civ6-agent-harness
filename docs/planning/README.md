# 文明 VI 决策引擎

给引擎一份结构化局面，或一张列出情景、预算和可选动作的表。引擎返回候选策略、上下界、剩余差距与停止原因。**最优性只覆盖输入模型中的目标、选项和约束。** 引擎不会发出游戏动作。模型仍需在同一会话读取局面，逐步决定并核对结果。

[对手干预、动态胜利回合与自动验证](victory.md) · 运行 `uv run --locked civ6 test planning` 核对规划、事件与 Hook。

## 单局决策与离线验证

实战不接入跨局经验库。模型根据规则和当前分支的可见事实提出候选、估计对手反应、选择目标并决定是否调用求解器。旧局的胜利路线、偏好分、对手行为和测试结论都不作为新局的输入。示例中的数值只为复现实验。

本局可以利用已经观察到的变化。比如本局邻国刚刚改变外交态度，模型可以重新判断风险。读档后，原分支后来发生的战争和投票结果不能用于新分支，即使地图种子相同。事件图的 `history` 仅表示该次求解所依据的可见行动与观察序列。

旧记录只进入独立的离线复核。测试可以据此发现规则实现错误，但不得把某局的成功打法写成实战默认值。配对实验各组应使用独立的模型上下文，避免把上一组的结果带入下一组。求解器仅处理显式输入，无法鉴别调用者手工写入的偏好来自哪一局。

## 按需比较

是否咨询由模型决定。日常决策可以直接做。若几个选择竞争同一批金币、争抢一个名额，或某项工期决定还能否追上对手，可先写出自己倾向的方案和担心的取舍，再按需比较。没有固定触发条件、调用频率或自动执行。每次调用只计算当前问题。

### 固定一个选择，其他安排还能怎么变

```sh
uv run --locked civ6 plan docs/planning/allocation.json --focus "city A" --nodes 60
uv run --locked civ6 plan docs/planning/science.json --focus "two stations" --nodes 200
```

第一个例子中，A 城买地只能得到 10 分。让 A 城维修，B 城就还有钱买地，联合得分 17。第二个例子比较眼下是否安排两个站点，后续可以根据各情景的真实可见信号再决定。用 `--focus` 指定当前组，不能提前固定要等未来信号才能做的决定。

- `data.alternatives` 每行对应一种选择。固定这一项后，其他组在同一预算和信息限制下重新求解。查看 `policy`、`scenarios` 了解其他安排、各情景得分与总开销。实机候选另有 `quoted_turns` 和 `spend_now`，后者只表示这一项的即时花费，用原生单位。总开销的整数尺度见 `context.units_per_resource`。
- `loss` 是固定该选项、其余决策最优时，相对本次比较范围最优值的损失区间。分数和损失都除以 `denominator`。设该项界限为 [L,U]，其他项的最大上界为 R，所有已知可行方案的最高分为 B。损失至少为 max(0,B−U)，至多为 max(0,R−L)。无可行见证时返回 null，不能算作零损失。上下界依赖于给定的收益和约束。
- `proven_best` 列出已证明选择本身不会损失最优值的选项，允许并列。其后续策略仍可能需要继续搜索，查看该行 `status`。没有证明时可以为空。`--nodes` 是所有候选共同分享的搜索边数上限，每项至少分一条。它不限制读日志、生成模型等耗时。
- 可重复使用 `--option` 只研究几个精确名称。未比较的选项列在 `omitted`，不在最优性范围内。信息价值对照 `--compare` 单独运行。

### 根据新观测重新决定

在已有日志上运行，不连接游戏。以下是本轮大哥伦比亚实验的序号示例，其他会话要换成自己的真实序号和城市 ID。

```sh
uv run --locked civ6 plan debug.jsonl --sequence 27 --preferences docs/planning/quito.json \
  --focus city:196610 --option produce:BUILDING:BUILDING_RESEARCH_LAB \
  --option produce:PROJECT:PROJECT_ENHANCE_DISTRICT_CAMPUS --nodes 200
uv run --locked civ6 plan debug.jsonl --previous-sequence 38 --sequence 73
```

第一条比较基多的两个选项，并允许另两城重新安排。第二条只用新局面求解，`data.observations` 列出两次读数中发生变化的字段，按旧值、新值排列。两条事件必须来自同一份连续日志、同一会话、同一玩家和世界，之间不能有读档或切换。观测差异不能直接解释为某个动作的因果效果。

实验中 #38 在 T229 读到实验室还需 4 回合，#73 到 T230 仍需 4 回合，基多生产力从 39.60 降至 31.20。`projected_finish_shift_turns` 为 +1，表示预计完工回合后移一回合。重复生产同名项目也可能出现这一信号。若调整会改变胜利路线，模型可以重新读取该城市的报价，按新的剩余时间和偏好比较，也可以维持当前安排。缺少报价时不会沿用旧候选。不能把原先的得分当作实测胜率。

授权实机时，可在原调试会话内调用 `game plan`。它默认读取研究数据，`--focus city:ID` 自动加入该城市的生产选项。`--focus`、`--option`、`--nodes` 和 `--preferences` 只供本地求解。普通的 `game decision` 不启动求解器。

```text
game plan --focus city:196610 --nodes 100 --preferences '{"horizon":5,"replan":true,"values":{"BUILDING_RESEARCH_LAB":10,"PROJECT_ENHANCE_DISTRICT_CAMPUS":8}}'
```

## 先试一个能算清楚的局面

在本版本的目录执行。四条命令都离线运行，JSON 中的 `data` 是求解结果。

```sh
uv run --locked civ6 plan docs/planning/allocation.json
uv run --locked civ6 plan docs/planning/allocation.json --nodes 3
uv run --locked civ6 plan docs/planning/science.json --compare
uv run --locked civ6 plan docs/planning/signals.json --compare
```

[两城配置](allocation.json) 共享 100 金和一个地块。单独看，A 城买地值 10 分，花 80 金。联合求解得到 A 城维修、B 城买地，花 90 金，收益 17 分，上下界均为 17。限制搜索时可观察差距。分数由输入指定。

[科技冲刺](science.json) 使用 T218 的航程和速度，假设两种未来。两项主提速均有效时省去备用，一项失效时才追加。两种计划都能保住达标情景数，情报对该目标的边际价值为零，仍可能节省项目。这里没有将节省资源作为第二个最优化目标。

[情报示例](signals.json) 中一名使者只能去一个城邦。能观察北方或南方信号时覆盖 2/2，观察不到时最多 1/2。这个例子用人为设定的收益演示条件分支。

## 使用棋局记录

```sh
uv run --locked civ6 plan debug.jsonl --sequence 177
uv run --locked civ6 plan debug-response-000176.json --preferences docs/planning/preferences.json
```

使用自己的日志路径和本次记录的序号。JSONL 精确选择 `get_decision_context` 的 `tool_result`，不自动选择最后一行。单个 JSON 可为原始响应、直接导出的结构化决策或下述情景模型。不能把文本简报、增量显示、存档二进制或已过期的建议当成新局面。

只有在获得实机授权并已使用此版本启动的原调试会话内，才使用下列命令。将城市编号替换为本局真实编号。

```text
game plan --include research congress --city 65536 131073
game plan --include research --city 65536 131073 --preferences '{"values":{"UNIT_BUILDER":5,"BUILDING_MARKET":4},"horizon":6,"replan":true,"purchases":true,"reserve":{"gold":40}}'
```

本地展示层只请求一次常规 `structured` 决策，`plan` 附在 `tool_result` 事件上，原始响应不变。原生读取本身可能涉及多次非原子的查询。未决、未知或终局不生成建议。读取失败先核对原请求，勿重发。投票阶段若被换回合请求拦下，保留原会话，不能用其他进程绕过。离线议会模型可独立研究假设。

### 怎样设目标

- 默认只考虑空队列和阻塞中的科技、市政。取未来 10 回合与剩余回合上限中的短者。能按期完成得“窗口长度 + 1 − 所需回合”，否则不计。它衡量完成速度，可能偏好很快却不重要的项目。
- [偏好文件](preferences.json) 的 `values` 用真实项目、单位、科技和市政标识指定完成价值，未列项不计。可以改成每个情景一项的非负整数数组，同时提供 `worlds` 与 `metric`。显式开启 `replan` 才会主动比较已有生产与科研安排。开启 `purchases` 后计入当前可用金币、信仰购买和已知目标的单位升级。两项均要求给出价值。
- `caps` 限制所选同名项目数量，`reserve` 保留余额。每座已指定城市选至多一项。购买与生产按互斥方案比较，未推算购买后的另一项生产收益。原生候选只是当前报价，项目的 `max_player_instances=1` 与已知航天里程碑在帝国范围共享。已完成或队首在建的同一里程碑不会再派给另一城。其他城市的队尾仍须查 `city queue CITY`，模组中大于 1 的原生次数限制未计算剩余额度。战略资源按现有库存和新开工成本分配，后续涨价与地块冲突须逐步复查。当前队列未知则跳过并警告。未读的主城或缺少工期出现在 `context.missing`。
- `context.clocks` 展示可见玩家当前速度下的航程时间和外交差额。只按当前速度外推。已启用科技胜利且有在途进度和正速度时，`context.science` 单独计算最早达标回合数及最少站数。每座纳入的城市最多增加一项持续 +1 的速度，联合比较轨道站和地面站，`station_cap` 可限制总数。新开工轨道站共享已读铝库存，在建或已有投入的站点按已付启动成本处理。缺失成本或库存时，`unpriced_aluminum_city_ids` 标出采用乐观假设的城市。地面站假定持续供电，未预测后续采铝和对手变化。该结论与常规城市建议分开，不能同时无条件执行。
- `ready_units` 和 `blockers` 提醒尚需处理的事务。移动、外交谈判、文化和宗教等领域不会自动模拟完整的下一回合。可把实际候选和情景收益列入通用模型。不得把 `hold` 当成已解决的游戏待办。

## 怎样读数学界限

`PASS` 表示命令运行成功。求解状态看 `data.status` 或事件中的 `plan.status`。

| 状态 | 含义 |
|---|---|
| optimal | 已找到可行策略且上下界相等。可能有并列解。 |
| budget | 达到搜索边数上限。下界为空说明尚未找到完整可行方案。 |
| infeasible | 已证明在输入约束下无可行策略。 |
| no_candidates | 局面有读数，指定范围内没有可评分的新选择。仍可查看胜利时钟。 |
| blocked | 会话或数据未确认，不能据此行动。离线输入错误会返回 BLOCKED 和错误原因。 |

`lower`、`upper`、`gap` 都使用同一分母 `denominator`。上下界分别来自已找到的完整可行策略，以及未搜索完的分支在放宽预算、前置关系和信息限制后的最大可能值。差距除以分母就是仍可能提升的最大值。它没有包含情景预测错误。评分是整数。金钱按各自 `units_per_resource` 换算，航程按 `units_per_distance` 换算。

`first_decisions` 给出当前不依赖未来信号的候选，`policy` 保存各条观察历史下的条件计划，`scenarios` 记录各情景收益与消耗。执行其中一步后重新读局和求解。同一回合也可能发生新变化。输入摘要与模型摘要用于复核，不代表实时有效性。

## 构建自己的决策模型

### 通用分配 portfolio

以 [allocation.json](allocation.json) 为模板。每个 `group` 选一个 `option`。若可以放弃，显式增加收益与消耗均为零的选项。各组名称唯一，组内选项名唯一。资源数量与收益使用非负整数，权重为正整数。

- `budgets` 定义每个情景独立遵守的共享上限。用容量为 1 的资源表示唯一席位、共享地块、互斥项目。选项的 `cost` 给出消耗。选项的 `requires` 如 `{"research":"writing"}` 要求之前的指定组作出这项选择。
- 情景 `worlds` 分别包含 `name`、可选 `weight` 和按时间出现的 `signals`。选项 `gain` 是标量或按情景顺序排列的数组。组的 `stage` 默认为 0，表示决策前能看到多少个信号。按阶段排序，同阶段按输入顺序。相同信号前缀必须选择相同动作。信号在输入中预先给出，不支持因动作而改变的观测分布。
- `metric` 可选 `expected` 加权平均分、`worst` 最差情景分、`coverage` 达到 `target` 的权重占比。覆盖率只针对声明的情景。不能将其当作整局真实胜率。
- `--nodes` 默认为 20000，限制尝试的策略边数，不是时间上限。计算成本也取决于情景数和输入大小。若第一步已有信号，且各情景预算独立，按首个可见信号分解。若第一步尚未观察到信号，则联合求解，防止偷看未来。
- `--compare` 给隐藏所有信号的对照策略相同的独立搜索预算，返回免费信息的价值区间。若区间上界仍低于获取信息的代价，就不值得查询。下界超过代价时才有确定的模型内净收益。前提是代价折算到同一目标单位，不影响其他约束。

### 议会 congress 与科技 race

[议会样例](council.json) 中每个议题选一组方向、目标和票数。价格表从第一票累计到第 n 票，`reserve` 保留部分支持。每个方向与目标的假设门槛和达标得分分别由 `threshold`、`points` 指定。必须列齐要比较的候选和所有需要投票的议题。引擎不推测隐藏投票，不把预算当成实际扣款，也不提交投票。

[科技样例](science.json) 的目标是指定期限内达标。进度和基础速度取本局值，`ready` 是从起点算起经过几次推进后生效。项目对窗口的贡献为 `max(0, horizon-ready) × boost`，参数可按情景变化。每组自动加入 `hold`。持续供电、资源可用与工期均是场景假设。跨越门槛后必须读取原生胜负。

## 核验

```sh
uv run --locked pytest -q tests/test_planning.py
lean -j1 docs/planning/Bounds.lean
uv run --locked python docs/planning/replay.py /path/to/archived/.scratch/civ6
```

最后一条需要原始 FO 至 FR 日志。先用仓内 SHA-256 核验，再以独立枚举检查编译后的模型。该对照共享局面转换逻辑。[Lean 文件](Bounds.lean) 证明上下界推理与信息价值的关键不等式，未形式化验证 Python 全部实现或游戏引擎。相关假设见[早期终局研究](../research/turn-policy/README.md)。

[大哥伦比亚第 229 回合实测](../acceptance/2026-12-13-planning-live/README.md)包含三组可离线穷举的实机模型，以及购买、排产和恢复后的核对结果。
