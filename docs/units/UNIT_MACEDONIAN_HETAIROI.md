# 139　伙友骑兵

[单位目录](README.md)　·　[← 持盾护卫](UNIT_MACEDONIAN_HYPASPIST.md)　·　[长生军 →](UNIT_PERSIAN_IMMORTAL.md)

文明特色　·　马其顿 · 亚历山大　·　`UNIT_MACEDONIAN_HETAIROI`

伙友骑兵替代骑手，出场可免费晋升重骑兵技能，靠近友方大将军时战力提高，击杀可获大将军点数。

**确认边界**

「敌军不可见，不能推断击杀」时，状态从「近战结算」转为「击杀未证实」。

实线为离线验证，虚线为静态规则或引擎结算。图中结论未经实机验证。

```mermaid
flowchart TD
    s0(["亚历山大解锁骑术"])
    s1["伙友骑兵替代骑手出场"]
    s2["重骑兵待命"]
    s3["可选重骑兵晋升"]
    s4["晋升待确认"]
    s5["等待下回合"]
    s6["大将军额外战力"]
    s7["近战预演"]
    s8["近战结算"]
    s9["击杀未证实"]
    s10["获得大将军点数"]
    s11["升级为骑士"]
    s12["原单位失效"]
    s0 -.->|"满足训练或购买条件"| s1
    s1 -->|"核对所有者、完整<br/>ID 和兵种"| s2
    s1 -.->|"出场获免费晋升机会"| s3
    s2 -->|"原生候选可选，经验可未满"| s3
    s3 -->|"候选失效，拒绝提交"| s2
    s3 -->|"提交一次，尚未读到晋升"| s4
    s4 -->|"原请求复查已获晋升且<br/>耗尽移动"| s5
    s2 -->|"攻击次数耗尽"| s5
    s5 -->|"新回合重新核验行动资格"| s2
    s2 -.->|"友方大将军同格或邻格"| s6
    s6 -.->|"引擎计入额外战力"| s7
    s2 -->|"路径和攻击获准，<br/>读取总战力"| s7
    s7 -->|"提交近战，回读伤害或<br/>攻击消耗"| s8
    s8 -->|"敌军不可见，不能推断击杀"| s9
    s8 -.->|"引擎判定击杀敌方单位"| s10
    s8 -->|"存活且攻击次数耗尽"| s5
    s8 -.->|"战死离场"| s12
    s2 -->|"核对目标兵种与实际扣费"| s11
    s2 -->|"同槽换人，原身份失效"| s12
```

游戏规则与界面　`Macedonia_Persia_GameplayData.xml` · `UnitAbilities.xml` · `UnitPromotionPopup.lua`

仓库实现与验证　[unit_promotions.py](../../src/civ_mcp/lua/unit_promotions.py) · [unit_transforms.py](../../src/civ_mcp/lua/unit_transforms.py) · [test_unique_promotions.py](../../tests/test_unique_promotions.py)
