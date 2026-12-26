# 121　奥克奇塔乌

[单位目录](README.md)　·　[← 装甲突袭骑兵](UNIT_MAPUCHE_MALON_RAIDER.md)　·　[皇家骑警 →](UNIT_CANADA_MOUNTIE.md)

文明特色　·　克里　·　`UNIT_CREE_OKIHTCITAW`

克里的奥克奇塔乌替代侦察兵，近战更强，登场时可免费选择一次侦察晋升。

**确认边界**

遇到「候选不明，暂缓并重查」时，保留「核对身份与晋升资格」状态。

实线为离线验证，虚线为静态规则或引擎结算。图中结论未经实机验证。

```mermaid
flowchart TD
    s0(["克里训练或金币购买"])
    s1["登场获免费晋升机会"]
    s2["核对身份与晋升资格"]
    s3["侦察晋升候选"]
    s4["晋升结果待确认"]
    s5["已习得所选晋升"]
    s6["陆地侦察待命"]
    s7["自动探索已受理"]
    s8["行军中断，核对落点"]
    s9["近战结算"]
    s10["旧身份失效"]
    s11["升级为散兵"]
    s0 -.->|"替代侦察兵，出场触发天赋"| s1
    s1 -->|"按完整单位编号查询"| s2
    s2 -->|"原生可选，如高山或游骑兵"| s3
    s2 -->|"候选不明，暂缓并重查"| s2
    s2 -->|"槽位换号或原单位消失"| s10
    s3 -->|"仅界面可见，拒绝提交"| s2
    s3 -->|"复核未习得且可选，<br/>提交一次"| s4
    s4 -->|"回执未齐，同参只复查"| s4
    s4 -->|"确认持有，回读余次与<br/>移动力"| s5
    s5 -->|"下回合复查已有晋升"| s2
    s2 -->|"无待选项且行动力恢复"| s6
    s6 -->|"探索事件与活动状态吻合"| s7
    s7 -->|"唤醒获准且恢复清醒"| s6
    s6 -->|"未到目标且移动队列已清"| s8
    s8 -->|"按实际落点重新下令"| s6
    s6 -->|"可达敌军，核实出手与伤害"| s9
    s9 -.->|"存活后复查行动与新晋升"| s2
    s9 -.->|"阵亡后旧编号停用"| s10
    s6 -->|"风云变幻下核实扣费及换号"| s11
```

游戏规则与界面　`Expansion1_Civilizations_Major.xml` · `Expansion1_UnitAbilities.xml` · `UnitPromotionPopup.lua`

仓库实现与验证　[unit_promotions.py](../../src/civ_mcp/lua/unit_promotions.py) · [unit_transforms.py](../../src/civ_mcp/lua/unit_transforms.py) · [test_unique_promotions.py](../../tests/test_unique_promotions.py)
