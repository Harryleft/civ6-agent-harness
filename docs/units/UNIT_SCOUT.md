# 021　侦察兵

[单位目录](README.md)　·　[← 大音乐家](UNIT_GREAT_MUSICIAN.md)　·　[散兵 →](UNIT_SKIRMISHER.md)

首批单位　·　侦察与近战　·　`UNIT_SCOUT`

侦察兵能被动反隐，手动移动可报告新见村庄和自然奇观。自动探索分开报告请求受理、当前操作和相邻回合位移。

**确认边界**

- 换回合时按本方完整 ID 和类型核对。探索入队看 `UnitOperationAdded` 第四参的操作索引，启动看 `UnitOperationStarted` 第三参的哈希。停用后清队且重新就绪才报告停止，未就绪只报告事件。回读前的新任务会使旧停止证据失效。
- `unit status` 的 `auto_exploring` 只表示读取时的状态。在同局、同回合，按本方完整 ID、类型和坐标核对单位。核心层 `GetOperationType()` 匹配探索哈希且 `HasPendingOperations()` 为真时返回 `true`。无操作且无待处理任务，或核实为其他操作时返回 `false`。冲突、身份变化或读取失败时返回 `null`，列入 `unknown_fields`。
- 实机观察中，侦察兵 1245192 在 T186 受理探索后和 T187 开始时都位于 (18,9)，剩余移动力从 0 恢复到 6。T188 未再次下令，单位移至 (14,6)。三次核心层操作哈希均为 `-1676983098`，与当局探索哈希相同，且都有待处理任务。三次界面 `IsAutomated()` 均为假。换回合须重新核实操作，原地不动也可能仍在探索。
- 相邻回合坐标变化时，单独报告起止位置和就绪状态。历史对局 `2026-10-22-gold-v2` T9 受理探索，T10、T11 坐标变化。位移不能证明终止原因或新探明的格子。
- `cancel_move` 只取消已核实的排队移动。`2026-10-20-windows-full-game-01` T121 无目的地，返回 `NO_QUEUED_MOVE`。无法核实当前探索身份时保留原活动，不能定向取消探索。

实线为离线验证，虚线为静态规则或引擎结算，粗线为证据不足。T186 至 T188 的探索状态另有实机原生读数佐证。

```mermaid
flowchart TD
    s0(["侦察兵进入名册"])
    s1["身份已核实，可行动"]
    s2["手动移动到达"]
    s3["新见村庄或自然奇观"]
    s4["发现隐蔽目标"]
    s5["存在排队目的地"]
    s6["当前操作为自动探索"]
    s7["已请求自动探索"]
    s8["探索请求已受理"]
    s9["自动探索停止"]
    s10["结果未知，保留原请求"]
    s11["行动力耗尽"]
    s12["原侦察兵身份失效"]
    s13["探索入队或启动"]
    s14["位置变化，任务未知"]
    s15["探索停用，尚未就绪"]
    s16["无目的地，保留活动"]
    s17["排队移动已取消"]
    s18["当前未自动探索"]
    s19["当前操作未知"]
    s0 -->|"本方完整 ID、坐标与<br/>就绪可读"| s1
    s1 -->|"路径与回读位置一致，<br/>含环绕接缝"| s2
    s2 -->|"对比移动前地图，<br/>现可见且有规则标记"| s3
    s1 -.->|"引擎按反隐能力判定可见性"| s4
    s4 -->|"敌军可见且近战路径可<br/>用才列为目标"| s1
    s1 -->|"原生队列指向另一格"| s5
    s5 -->|"取消后原地且队列为空"| s17
    s5 -->|"取消后位置或队列不明"| s10
    s1 -->|"自动探索资格明确允许，<br/>已派发"| s7
    s7 -->|"同单位探索事件匹配，<br/>未显式拒绝"| s8
    s7 -->|"缺少事件或原生返回矛盾"| s10
    s10 -->|"原探索事件延迟到达，<br/>仅回读"| s8
    s8 -->|"重开或换回合，探索停用、<br/>清队且重新就绪"| s9
    s8 -->|"换回合匹配探索索引或哈希"| s13
    s8 -->|"换回合停用并清队，<br/>回读未就绪"| s15
    s1 -->|"相邻回合坐标不同"| s14
    s8 -->|"无排队目的地，<br/>取消移动不发命令"| s16
    s9 -->|"同回合重开或<br/>新回合再核对原单位"| s1
    s8 -->|"核心层探索哈希匹配，<br/>有待处理任务"| s6
    s6 -->|"次回合再核实探索操作<br/>T187 原地、T188 移动后仍在探索"| s6
    s6 -->|"无操作且无待处理任务，<br/>或核实为其他操作"| s18
    s8 -->|"身份不符、读数冲突或缺失"| s19
    s16 ==>|"缺定向取消探索证据"| s9
    s2 -->|"剩余行动力为零"| s11
    s11 -->|"下一回合重新读到就绪"| s1
    s1 -->|"升级后类型改变，或<br/>原单位离开名册"| s12
```

游戏规则与界面　`Units.xml` · `UnitAbilities.xml` · `UnitOperations.xml` · `UnitCommands.xml` · `UnitPanel.lua` · `WorldTracker.lua` · `WorldInput.lua`

仓库实现与验证　[units.py](../../src/civ_mcp/lua/units.py) · [unit_tasks.py](../../src/civ_mcp/lua/unit_tasks.py) · [unit_status.py](../../src/civ_mcp/lua/unit_status.py) · [notifications.py](../../src/civ_mcp/lua/notifications.py) · [end_turn.py](../../src/civ_mcp/end_turn.py) · [game_state.py](../../src/civ_mcp/game_state.py) · [test_scout_stop.py](../../tests/test_scout_stop.py) · [test_unit_tasks.py](../../tests/test_unit_tasks.py) · [test_unit_status.py](../../tests/test_unit_status.py) · [test_cancel_move.py](../../tests/test_cancel_move.py)
