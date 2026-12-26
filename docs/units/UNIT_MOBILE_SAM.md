# 064　防空导弹车

[单位目录](README.md)　·　[← 防空炮](UNIT_ANTIAIR_GUN.md)　·　[末日机甲 →](UNIT_GIANT_DEATH_ROBOT.md)

首批单位　·　支援与末日机甲　·　`UNIT_MOBILE_SAM`

防空导弹车随陆军机动，为一格内的单位提供防空与防核掩护。回合报告分别记录本车参战、拦截提示和可见爆点。

**确认边界**

- `CombatVisEnd` 的 `ANTI_AIR` 角色可确认本车参战。`INTERCEPTOR` 是独立角色。面板显示防空强度预览，受伤事件没有伤害来源。
- 回合间仅当默认战报完整匹配 `LOC_COMBAT_ICBM_DESTROYED` 时记录洲际导弹拦截提示。`WMDDetonated` 只记录当时可见的爆点。两者均无拦截者编号，同回合或同格不能证明本车造成伤害、击落目标或拦截成败。
- 安装包记录了默认战报入口和情景模式的引爆回调。历史对局仅核实 T213 出现及后续在册，未核实普通对局是否派发这两条信号。
- 缺少原生逐格防空覆盖清单，未收到战斗可视化事件时无法确认是否参战。

实线为离线验证，虚线为静态规则或引擎结算，粗线为证据不足。图中结论未经实机验证。

```mermaid
flowchart TD
    s0(["发现防空导弹车"])
    s1["本方支援单位就位"]
    s2["可见防空威胁"]
    s3["与同格陆军结伴"]
    s4["移动请求已提交"]
    s5["按实到位置部署"]
    s6["效果待回读"]
    s7["身份失效，停止沿用"]
    s8["被动防空与防核掩护"]
    s9["确认参与防空"]
    s10["拦截战果未知"]
    s11["名册消失，原因待核"]
    s12["确认战死"]
    s13["洲际导弹拦截提示"]
    s14["可见核爆点"]
    s0 -->|"本方名册或防空炮升级<br/>已核实"| s1
    s0 -->|"外军可见且有防空能力"| s2
    s1 -->|"护卫事件与双方状态匹配"| s3
    s3 -->|"解除编队已回读"| s1
    s1 -->|"编队已发，回包丢失"| s6
    s6 -->|"原请求复核通过，未重发"| s3
    s1 -->|"完整编号与当前槽位不符"| s7
    s1 -->|"路径与目标获准"| s4
    s4 -->|"回读到达或途中中断"| s5
    s1 -.->|"原地自动掩护"| s8
    s5 -.->|"符合防空覆盖条件"| s8
    s3 -.->|"护卫编队内被动防空"| s8
    s8 -->|"回合间防空事件匹配本车"| s9
    s8 -->|"无匹配回执，不推定成败"| s10
    s1 -->|"回合间精确匹配战报"| s13
    s1 -->|"引爆时地块可见"| s14
    s13 ==>|"缺少拦截者编号"| s10
    s14 ==>|"爆点不能证明本车失守"| s10
    s9 ==>|"缺少伤害与拦截结果归因"| s10
    s9 -->|"下一回合本车仍在册"| s1
    s9 -->|"下一回合原编号缺席"| s11
    s11 -->|"独立阵亡事件匹配且无冲突"| s12
```

游戏规则与界面　`Units.xml:747–748,839` · `UnitAbilities.xml:432,531` · `Vanilla_zh_Hans_CN.xml:47315–47316` · `UnitPanel.lua:3193–3199` · `UnitFlagManager.lua:1558,1739–1745` · `StatusMessagePanel.lua:35–42,227–229` · `Combat_Text.xml:122–123` · `CivRoyaleScenario_Announcer.lua:93,131`

仓库实现与验证　[units.py](../../src/civ_mcp/lua/units.py) · [unit_transforms.py](../../src/civ_mcp/lua/unit_transforms.py) · [notifications.py](../../src/civ_mcp/lua/notifications.py) · [end_turn.py](../../src/civ_mcp/end_turn.py) · [game_state.py](../../src/civ_mcp/game_state.py) · [test_air_defence.py](../../tests/test_air_defence.py) · [test_sam_interturn.py](../../tests/test_sam_interturn.py)
