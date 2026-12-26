# 间谍状态、换俘和历史回放

在同一 `civ6 debug` 会话里，先用 `spy status` 建立名册。派遣、晋升、逃脱或结束回合后，再读一次。需要追溯原因时用 `spy history`。这两个命令和 `spy plan` 都只查询局面，每次读取一份包含间谍、单位、城市、通知和玩家身份的结构化决策。原始回执仍在 `result`，间谍信息在同一事件的 `spy_lifecycle`。

`game decision --view structured --include spies` 也会更新记录。只想快速看当前可用的命令和目标时，可以用 `spy list`。它返回文本，不更新历史。

## 读懂一名间谍的经历

下图用一条常见路径说明状态如何变化。读取的间隔较长时，记录可以跳过未观察到的中间状态。

```mermaid
flowchart LR
    idle[空闲] -->|派往另一城市| travel[在途]
    travel -->|到站后重新核对 ID| idle
    idle -->|观察到任务| mission[执行中]
    mission -->|不再执行| idle
    mission -->|需要选择路线| escape[逃脱选择中]
    escape -->|在返程名册出现| travel
    mission -->|俘虏名册确认| captive[被俘]
    escape -->|俘虏名册确认| captive
    captive -->|观察到归队| idle
    mission -->|名册消失且原因未明| missing[去向未明]
    missing -->|收到匹配的阵亡通知| killed[阵亡]
```

以已存的埃及对局为例。第 246 回合，巴希蒂正在选择逃跑路线。一个分支选了机场，随后她在途中，到第 247 回合才重新出现在亚历山大。她出城前的单位 ID 是 2228224，归队后的 ID 是 2293760。另两次读档选择了市中心和港口，各自保留在独立分支。

在机场分支里，巴希蒂晋升后执行反间谍任务，预计第 255 回合结束。第 248 回合名册已显示她空闲。这个例子有三种不同的证据。

| 在历史里看哪里 | 能回答的问题 | 这个例子的结论 |
| --- | --- | --- |
| `confirmed_orders` | 哪些请求收到了与本人的完整单位 ID 匹配的确认？ | 选了机场，后来选择了晋升并启动反间谍任务 |
| `changes` | 每次观察到人员状态、地点、等级或单位 ID 变化时发生了什么？ | 逃脱选择中 → 途中 → 空闲 → 任务中 → 空闲 |
| `assignments` | 任务何时首次可见、预计何时结束、何时已不再执行，有何结果？ | `due_turn=255`，`first_inactive_turn=248`，结果仍未知 |

`spy_id` 只在本会话的一个分支内用于追踪。下达命令使用当前名册里的 `unit_id`。被俘者按原主和 `name_index` 识别，交易还要核对扣押方。原生编号缺失时，只在前后名册都没有同名歧义、所属玩家和等级一致、去向符合状态变化时关联。标有 `*_inferred` 的关联属于推断。到站还须核对目的地和预计到达回合。状态机不会把两个不同的在图单位仅凭同名合并。

| `status` | 当前含义 | 下一步 |
| --- | --- | --- |
| `idle` | 空闲 | 核对 `needs_promotion`、合法任务和目标 |
| `in_transit` | 在途 | 看 `return_turn`，抵达后重读完整 ID |
| `on_mission` | 正在执行任务 | 核对 `current_mission` 和 `mission_end_turn` |
| `escaping` | 需要选择逃跑路线 | 只从 `escape_routes` 里选。路线确认后继续观察去向 |
| `captured` | 出现在俘虏名册中 | 核对 `owner` 和 `holder`，区分我方被俘与我方扣押 |
| `missing` | 本次完整名册中未找到，或缺少可靠的身份关联 | 检查 `loss_evidence` 和下一次名册，不沿用旧 ID |
| `killed` | 名册中已消失，且有对应原生 ID 的阵亡通知 | 保留历史，停止派遣 |
| `unknown` | 游戏未能确定当前活动 | 等待可信的下一次观察 |

`capacity` 单独列出上限、我方人数、正在训练间谍的城市和空余名额。途中和被俘的我方间谍仍计入人数，扣押的外国间谍不占我方名额。读不到上限时，空余名额为 `null`。

晋升资格随状态变化。选择技能前用 `unit promotions 单位ID` 获取可选项。只有实际下达 `unit promote` 且收到匹配的回执，才会记录所选晋升。回合内资格消失本身不能证明已晋升。

## 刚晋升的间谍何时适合反间谍

晋升回执会记录文明、种子、玩家和回合。晋升后即使第一次读取名册，`spy plan` 会把这名间谍的反间谍选项标为 `deferred`，给出 `counterspy_after_promotion` 提醒，并从本回合建议里移除。下一回合再查。手动派遣仍可用。只看到剩余移动力为零，或重新开会话后看不到晋升回执时，规划器无法判断这项风险。

游戏有时先接受派遣，在下一回合结算时又清除任务。若 `turn status` 显示原回合重新要求单位行动，先用 `turn end` 核对原请求。收到 `REOPENED_LOCAL` 后再读 `spy history`。例如哈马迪原定 241 回合完成，234 回合游戏停用并清除了同一单位的任务，回合没有推进。此时 `interruption.early=true`，`result` 仍为空。游戏没有解释清除原因，`deactivation_data1` 只是原生参数。重新派遣会另记一条任务。

## 任务成功和人员被俘可以同时成立

`assignments` 分开记录任务结果 `result`、收益 `reward`、暴露 `detected` 和通知报告的人员结局 `fate`。例如窃取 215 金币后被俘，可能同时看到 `result="success"`、`reward={"gold":215}`、`fate="captured"`。如果只看见俘虏名册，人员状态是 `captured`，任务结果仍为 `null`。

- `evidence` 里标为 `verified` 的通知有匹配的本方完整单位 ID，并通过了名字、地点、任务和时间窗口核验。报告相互矛盾时，相关字段留空，并写入 `conflicts`。
- `spy history` 的 `recent_missions` 来自本方间谍总览，最多十条。游戏要求选择逃跑路线时，选完才显示该次结果。能按姓名、任务、城市、地块和到期回合唯一匹配时，履历保存 `native_report` 并标为 `result_basis="native_history"`。例如破坏火箭研究后逃脱，`initial=FAIL_MUST_ESCAPE` 表示破坏失败。同样的值出现在 `escape` 则表示成功逃脱。两项分开解读。
- 缺少原生单位 ID 的通知保留为 `candidate`。情报源通知若与已确认的订单、到期前后的同一单位、唯一姓名、城市及其所属玩家、地块全部相符，履历会把该次结果和收益标为 `corroborated`。例如费米得到 2 级加成，通知报告持续 12 回合，邯郸的 `source_turns_remaining` 从 0 升至 12。后者是城市当前剩余时长，和通知里的发放总时长分开记录。证据矛盾时撤回推断。其余候选通知的 `reported_*` 仅供核对，不从国库变化倒推。
- 观察有间隔时，只能知道最后一次看见任务和第一次发现它已不在执行的回合。没有读到的中间任务可能缺失。重复查看不会重复计数，同一个请求 ID 只记一次。
- 超时先在原会话用 `pending` 核对。会话未决时，查看原始回执和下一步提示，不自动重发。

## 多名间谍一起选任务

`spy plan` 默认列出候选。要比较任务，按原生英文任务标识提供自己的估计。以下数字仅供演示。

```text
spy plan --preferences '{"LISTENING_POST":{"value":15,"success_pct":80,"loss":20,"loss_pct":10},"GAIN_SOURCES":{"value":9,"success_pct":100,"loss":0,"loss_pct":0}}'
```

每个任务的估值为 `(value × success_pct − loss × loss_pct) / 100`。成功和损失可以同时发生，两个概率各自取 0 到 100 的整数。估值按任务类型共用，程序不会编造某座城市的成功率。未估值的任务仍列在候选里。若 A、B 都能在同一地块建立情报站，只有 A 能获取情报源，先给 A 选价值 10 的情报站会挡住 B。联合分配可以让 A 获取情报源、B 建立情报站，合计价值 19。

查看 `spy_lifecycle.plan`。程序允许暂不行动，避开已占用和相互冲突的排他任务。需要逃脱或活动未知时先处理提示。只有 `optimal` 表示在当前有估值的可见选择中已证明最优，`budget` 表示搜索预算用尽。建议不会自动派遣，执行一个动作后应重新查询。

## 换俘

先用 `spy status` 和 `trade options 玩家ID` 对照当前名册与交易方向。每方最多选一人。以下示例向玩家 1 提议用我方扣押的 0 号间谍和 20 金币，换回对方扣押的我方 24 号间谍。

```text
trade propose 1 --offer-captive 0 --request-captive 24 --offer-gold 20 --mode test
```

可以只给出一方的间谍。`--mode test` 会向游戏询价，不接受交易。决定成交时才显式使用 `--mode send`。系统在建立草案和最终接受前核验双方身份及交易条款。直接调用 MCP 时，普通交易省略模式仍按发送处理，默认值 `send_non_captive` 不能授权换俘。

成交回执中的 `captive_release="unverified"` 提醒你继续读取名册。俘虏记录消失只能证明当前不在该名册，仍需核对是否已在途中或重新归队。不要因为尚未看到归队而再次支付。

## 离线回放

在终端运行以下命令，把文件名换成已有会话从第一行开始的完整日志。第二条示例只回放到编号 137 的名册回执，使用与 `--preferences` 相同结构的 JSON 文件比较当时的选择。换用其他日志时，用该日志中 `tool_result` 的 `sequence` 替换 137。

```sh
civ6 logs spies --file debug.jsonl
civ6 logs spies --file debug.jsonl --through 137 --preferences estimates.json
```

上面的埃及对局在回执 137 时有一名间谍可以在邯郸建立情报站。采用示例估值，回放返回 `LISTENING_POST`，目标为 `[23, 29]`，预期价值为 10。到回执 176 已没有可选任务，结果变成 `no_candidates`。两次回放都没有提交指令。

回放按原始请求与回执重建 `branches`，不采信日志中已有的推断。跨会话、序号不连续、响应和请求不匹配时拒绝拼接。读档、切换席位、原始 Lua 调用、身份变化或回合倒退会分段。旧版单人会话缺少交接标记时，回放在 `legacy_frames` 里计数。离线建议只接受以有效名册观察结尾的片段。新开的会话不会继承旧的操作权限。

开发验证可运行 `civ6 test spies`。状态转换在 [spy_lifecycle.py](../../src/civ_mcp/spy_lifecycle.py)，通知归因在 [spy_evidence.py](../../src/civ_mcp/spy_evidence.py)，联合分配在 [spy_advice.py](../../src/civ_mcp/spy_advice.py)。[spy_history.py](../../src/civ_mcp/devtools/spy_history.py) 负责接入会话和离线日志。
