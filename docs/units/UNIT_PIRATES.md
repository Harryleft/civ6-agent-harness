# 178　海岸巡逻队

[单位目录](README.md)　·　[← 加利恩帆船](UNIT_GALLEON.md)　·　[苏丹亲兵 →](UNIT_OTTOMAN_JANISSARY.md)

情景专属　·　海盗　·　`UNIT_PIRATES`

海盗船派员上岸，岸队锁定经验，可劫城、寻宝或埋宝，回船时转回船员。

**确认边界**

「得分或改良回读不符」时，状态从「原地埋宝」转为「待核原请求」。

实线为离线验证，虚线为静态规则或引擎结算。图中结论未经实机验证。

```mermaid
flowchart TD
    s0(["海盗船靠岸"])
    s1["派队登陆"]
    s2["岸队可行动"]
    s3["陆上近战"]
    s4["劫城结算"]
    s5["劫掠埋藏宝箱"]
    s6["原地埋宝"]
    s7["等待下回合"]
    s8["登上己方船只"]
    s9["岸队消失，船员增加"]
    s10["待核原请求"]
    s11["原岸队失效"]
    s0 -->|"船员及移动足，邻陆可登陆"| s1
    s1 -->|"船员和移动扣除，<br/>新岸队落点与身份吻合"| s2
    s1 -->|"只有扣费或回执丢失"| s10
    s10 -->|"同回合补见登陆或埋宝结果"| s2
    s2 -->|"原生许可近战或攻城"| s3
    s3 -->|"仍有移动及攻击次数"| s2
    s3 -.->|"市中心外防耗尽，重置防御"| s4
    s4 -.->|"存活，冷却外另获金币<br/>和恶名"| s2
    s2 -->|"无主地非自有宝箱，<br/>原生许可且损毁"| s5
    s5 -.->|"情景发放金币和宝藏分，<br/>移除相关藏宝图"| s2
    s2 -->|"无主空地可建且余额足"| s6
    s6 -->|"保留岸队，验自有宝箱、<br/>扣费及得分"| s2
    s6 -->|"得分或改良回读不符"| s10
    s2 -->|"移动不足，回船未提交"| s7
    s7 -->|"新回合重新核验身份与移动"| s2
    s2 -->|"相邻水格有己方船且可回船"| s8
    s8 -->|"确认原队移除及同船增员"| s9
    s8 -->|"仅见消失或接收船变更"| s10
    s2 -.->|"战死或破产哗变被移除"| s11
```

游戏规则与界面　`PiratesScenario_Units.xml` · `PiratesScenario_UnitAbilities.xml` · `PiratesScenario_UnitCommandDefs.lua`

仓库实现与验证　[scenario_actions.py](../../src/civ_mcp/lua/scenario_actions.py) · [pillage.py](../../src/civ_mcp/lua/pillage.py) · [test_scenario_actions.py](../../tests/test_scenario_actions.py)
