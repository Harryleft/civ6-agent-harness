# 118　怯薛歹

[单位目录](README.md)　·　[← 七省级护卫舰](UNIT_DE_ZEVEN_PROVINCIEN.md)　·　[赫雷苏维季战士 →](UNIT_GEORGIAN_KHEVSURETI.md)

文明特色　·　蒙古　·　`UNIT_MONGOLIAN_KESHIG`

蒙古怯薛歹能远射，与平民或支援单位编队后可共享骑兵的移动力。

**确认边界**

「缺少事件或状态未同步」时，状态从「申请护卫编队」转为「编队结果未知」。

实线为离线验证，虚线为静态规则或引擎结算。图中结论未经实机验证。

```mermaid
flowchart TD
    s0(["蒙古解锁马镫"])
    s1["怯薛歹在场"]
    s2["同格护卫候选"]
    s3["申请护卫编队"]
    s4["编队结果未知"]
    s5["护卫关系已确认"]
    s6["共享移动力"]
    s7["远射结算"]
    s8["原护卫证据失效"]
    s9["升级为野战加农炮"]
    s0 -.->|"满足资源条件后训练或购买"| s1
    s1 -->|"获准移至平民或支援单位格"| s2
    s1 -->|"同类陆战单位占格，<br/>拒绝移动"| s1
    s2 -->|"同格且原生候选唯一匹配"| s3
    s2 -->|"已分离或原生资格撤销"| s1
    s3 -->|"配对事件及双方人数吻合"| s5
    s3 -->|"缺少事件或状态未同步"| s4
    s4 -->|"同回合按原参数仅回读"| s5
    s4 -->|"已换回合或对象变型，<br/>仍未知"| s8
    s5 -.->|"引擎应用护卫机动能力"| s6
    s6 -->|"下回合回读双方仍在编队"| s5
    s5 -->|"解散后两单位各自保留"| s1
    s1 -->|"可见敌军在射程内且允<br/>许远射"| s7
    s5 -->|"护卫中仍按原生资格远射"| s7
    s7 -->|"攻击次数减少并回读目<br/>标伤害"| s1
    s1 -->|"回读升级类型与费用扣除"| s9
```

游戏规则与界面　`Expansion1_Units_Major.xml` · `Expansion1_UnitAbilities.xml` · `UnitPanel.lua`

仓库实现与验证　[unit_formations.py](../../src/civ_mcp/lua/unit_formations.py) · [units.py](../../src/civ_mcp/lua/units.py) · [test_unique_escorts.py](../../tests/test_unique_escorts.py)
