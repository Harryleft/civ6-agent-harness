# 单位查询、行动与确认

在同一个 `civ6 debug` 会话中，先用 `unit list` 找到完整单位 ID，再用 `unit status ID` 核对类型、坐标、活动、能力和剩余次数。升级、合编、转属后重新取 ID，旧槽位可能已经分配给其他单位。

从[单位目录](../units/README.md)进入对应状态图。每一页都区分了离线验证的路径、引擎结算的规则和仍缺证据的结果。不同资料片、模式和情景启用的行动不同。读取不到的数值保留未知，不能按零处理。

## 命名与继承

先用 `unit naming ID` 读取当前单位，再用 `unit name ID "天火 一队"` 命名。两条命令对应 `get_unit_naming` 和 `name_unit`，适用于[军事及支援单位](../units/README.md#军事单位命名)。沿用本方完整单位 ID。名称限 1 至 48 个可打印字符，不能全为空白。`--dry-run` 只校验参数，不读取游戏许可。

- `current_name` 是游戏原始名称，默认时通常是本地化键。`default_name` 来自该兵种的规则行，`display_name` 是显示文本。`custom_name` 比较原始名称与默认键，不能用译名判断。无法核实的字段保留为空。
- `can_name` 结合当前回合、全局改名能力与原生 `NAME_UNIT` 许可。命令可见（`command_visible`）并不代表可执行（`command_allowed`）。实测野战加农炮在 45 点经验、2 级一次晋升时无权命名，取得第二项晋升到 3 级后获准，无需先合编。其他单位仍应逐次查许可。
- 首次命名和再次改名使用同一命令。回读同一单位的新名后才确认。传入当前原名只回读，`noop=true`、`submitted=false`。已有自定义名时，换名需要引擎重新许可。被拒返回 `RENAME_NOT_ALLOWED`，保留旧名。未知结果用原 ID 和原参数复查，避免重复下令。摇滚乐队另用 `unit name-rock-band`。
- 合编或升级确认后，查看结构化回执 `outcome.data.name_transfer`。`before` 逐个记录原单位，`after` 记录实际存活或新建的单位。逐项看 `name_retained`，原自定义名仍为同一自定义名时为真，明确变更或恢复默认时为假。原来无自定义名或证据不全时为空。双方原名相同，只能确认文字保留。编队护送、晋升和升级兵种分开处理。

### 实机对照

在独立测试局中，用调试器放置单位、补经验和行动力。命名、晋升、合编和升级均走游戏原生命令。结果仅对应下列场景。

| 操作 | 实际回读 |
| --- | --- |
| 军团、军队 | 两门有不同名称的野战加农炮合编，交换发起方再测，两次均沿用发起方名称。「北境第一炮队」再编成军队后仍保留。 |
| 舰队、无敌舰队 | 无名四段帆船吸收名为「海隼」的舰队，保留自己的编号，继承了对方的名字。 |
| 升级兵种 | 野战加农炮军队升级为机关枪队、四段帆船无敌舰队升级为战舰、勇士和火枪手军团分别升级为机械化步兵，均沿用原自定义名。默认名的苏美尔战车随兵种更新显示名。 |
| 跨回合、读档 | 火箭炮、战舰、喷气式战斗机在下一回合仍拒绝换名。读档后，野战加农炮保留原名，仍拒绝换名。若规则开放再次改名，执行与回读路径已做离线模拟。 |

### 逐类结果

按本机安装包核对 150 种陆战、海军、空军和支援单位。原版实测 145 种，其中 133 种至少一次命名成功。对这 133 种逐一重试同名、申请不同名称、再查原名，同名均未重发，不同名称均未获许可，名称未变。另有 73 种实测升级后保留自定义名。这里按升级前的兵种去重，不代表所有可能的升级路线。

| 测试局 | 实测种数 | 首次命名成功 | 边界 |
| --- | ---: | ---: | --- |
| 苏美尔，第 186 回合 | 97 | 88 | 9 种支援单位未获许可。新建的末日机甲 3 级、零普通晋升，获准命名。 |
| 埃及，第 243 回合 | 28 | 27 | 吸血鬼在 1 级即可命名。邪教徒未获许可。 |
| 英雄与传奇、天启、丧尸围城同时启用，第 1 回合 | 14 | 12 | 初始 14 种均无许可。调试器注入经验后，11 位战斗英雄和探险骑士经两次原生晋升获准。预言者 3 级、丧尸 1 级仍未获准。此处注入经验只用来测试边界，不能据此推断正常玩法可以积累经验。 |
| 维京人、波兰、尼罗河、黑死病情景 | 6 | 6 | 用调试器创建本方样本，各单位在 3 级时获准。部分单位正常玩法中仅由对手持有。 |

海盗情景的单桅帆船、前桅横帆双桅船、加利恩帆船、海岸巡逻队，以及红死风暴的受损末日机甲，仅做规则核查与离线模拟。两种情景不支持单机模式。本轮未实测这 5 种的命名许可。

所有 150 种均用实际规则行和模拟的原生许可核对首次命名、同名、换名拒绝和换名获准四条路径。另对 115 种可能合编的单位模拟两级合编，对 100 个升级源模拟保留、恢复默认名和读数缺失。这些模拟验证程序如何处理回执，实际是否允许仍由游戏决定。

## 空投和巡逻

下面用虚构编号演示。前两条读取状态，最后一条的 `--dry-run` 只检查命令参数。实际下令需要换成本局的编号和许可目标，并去掉该选项。

```text
unit status 851974
unit air-targets 851974 paradrop
unit paradrop 851974 18 18 --dry-run
```

| 目的 | 查询 | 需要核实的结果 |
| --- | --- | --- |
| [特种部队](../units/UNIT_SPEC_OPS.md)空投、空运、机甲跳跃 | `unit air-targets ID paradrop`，动作也可用 `airlift` 或 `move-jump` | 原单位到达目标，行动力减少 |
| [战斗机](../units/UNIT_FIGHTER.md)巡逻 | `unit air-targets ID air-patrol` | `unit air-patrol ID X Y` 和 `unit deploy ID X Y` 共用部署操作，须核对坐标与拦截活动 |
| 返航或转场 | `unit air-targets ID return-to-base` 或 `unit air-targets ID rebase` | 核对基地及驻机信息。返航还需确认结束拦截。城市和航母重叠时，单凭坐标无法确认登舰 |

用 `unit combat-preview ID X Y` 查看[防空炮](../units/UNIT_ANTIAIR_GUN.md)等单位的预估角色 `air_defense.estimated_anti_air`、原生修正说明和其他可见候选 `visible_candidates`。实战的 `anti_air_strength_modifier` 是总修正，`visible_anti_air_candidates` 不代表逐台输出。

主动空袭用 `defender_damage`、`anti_air_damage`、`interceptor_damage` 区分直接守军、防空单位与拦截机的输出。对应的 `*_source` 仅在可见且身份匹配时给出玩家、完整编号和单位类型。跨回合报告分别列出防空单位和拦截机。可见敌机在同一场回放中的受损量单独报告。只有阵亡事件中的双方玩家与完整编号都吻合、来源无冲突且原机槽为空，才向防空单位记一次击落。即使确认击落，也不能把所有伤害算给它。洲际导弹拦截提示和可见核爆点都不提供拦截者编号。

[导弹巡洋舰](../units/UNIT_MISSILE_CRUISER.md)可区分自卫和掩护友舰。角色输出缺失时，只报告能确认的参战身份和可见总损伤。[航母](../units/UNIT_AIRCRAFT_CARRIER.md)消失后，按上一回合的甲板名单核对各机的机主、完整编号、现驻地与损毁通知。舰机同回合消失不能证明连带损失。主动近战的战沉证据齐全时返回 `carrier_sunk`。主动近战与跨回合受击均可用 `removed_with_carrier` 标出战前在舰、同场紧邻舰体移除且战后缺席的飞机。逐机击杀或转场须另查。

## 演出、战斗和核武

- [摇滚乐队](../units/UNIT_ROCK_BAND.md)先查 `unit rock-band ID`，确认当前场地允许演出。需要命名时用 `unit name-rock-band ID "乐队名"`。用 `unit concert ID` 演出后，核对旅游业绩及乐队存续或解散的证据。总旅游业绩不能按文明拆分。
- `unit combat-preview ID X Y` 读取原生预估。攻城时分开显示城墙和目标伤害。波斯长生军近战预览加 `--immortal-melee`，实际近战使用 `unit immortal-melee ID X Y`。战后分别读取血量、移动力和剩余攻击次数。近战或抗骑兵攻击仍有城墙的城心时，用 `battering_ram.candidate_unit_ids` 查看[破城槌](../units/UNIT_BATTERING_RAM.md)候选，用 `battering_ram.candidate_context` 查看支援类型。城市未易主且外防上限未变时，再查 `ram_context_at_submit`。多台合格槌优先记为 `multiple_candidates`，攻城塔和阿卡德支援另查。用 `wall_damage_event` 与 `combat_wall_damage` 核对城防和战斗两类事件，单场总量无法拆出支援贡献。选择下一次行动时重新检查资格。
- `unit wmd-status` 读取游戏内两类库存、投送单位和发射井。各单位按 `unit_type` 列出两种装置的 `can_start` 和 `visible_targets`。只有明确选择来源、类型和可见目标才会提交。普通攻击不会自动改用核武，可能引发新战争时拒绝。单位指令为 `unit nuclear-strike ID X Y` 或 `unit thermonuclear-strike ID X Y`。发射井指令为 `city silo-strike CITY SX SY ACTION X Y`，其中 `SX SY` 是井的位置，`ACTION` 用 `nuclear_strike` 或 `thermonuclear_strike`。

先核对原请求的操作开始事件和对应库存减少一枚。单位投送缺少开始事件时，可以用匹配的入队与结束事件确认操作。再按下表核对结果。

| 回执 | 判读 |
| --- | --- |
| `WMD_INTERCEPTED` | 已核实[防空导弹车](../units/UNIT_MOBILE_SAM.md)参与拦截。发射井和[核潜艇](../units/UNIT_NUCLEAR_SUBMARINE.md)分别标为 `SILO`、`UNIT_ICBM`。只有[轰炸机](../units/UNIT_BOMBER.md)或[喷气式轰炸机](../units/UNIT_JET_BOMBER.md)空投受阻时才有 `aircraft:destroyed` 或 `aircraft:survived` |
| `WMD_CONFIRMED` | 已引爆。`effect` 给出匹配的 `WMDDetonated`，仅在引擎未提供该事件接口时才用目标辐射增加 `fallout_increased`。不返回 `aircraft` |
| 待核 | 库存减少无法单独证明引爆或拦截。先查 `pending`，按提示复查原请求 |

## 其他常用入口

| 查询 | 用途 |
| --- | --- |
| `unit status ID` | [侦察兵](../units/UNIT_SCOUT.md)的 `auto_exploring` 读取核心层当前探索指令。真值表示正在探索，假值表示已核实其他操作或空闲，未知时不能据此判定停用 |
| `unit cancel-explore ID` | 定向取消无排队目的地的本方侦察兵自动探索。核对活动、原生取消事件和核心层停止状态，已停用或改做其他任务时拒绝提交 |
| `unit tasks` | 核对建造者位置、替换代价、邻格施工建议和受损道路。远处建议须就位复查。收获、植树、加速奇观分别用 `unit harvest-resource ID`、`unit plant-forest ID`、`unit wonder-production ID` |
| `trade origins ID` | 找到商人可转入的自有城市。商人已有路线时先核对在途状态 |
| `great-person advisor ID` | 查看伟人身份、激活与转移候选。[大作家](../units/UNIT_GREAT_WRITER.md)在可激活且原生作品明细无冲突时显示余次，多部时 `Native command preview` 列出整份清单，首项仅为候选，`next work` 为 `unknown`。仅余一部才确认下一件。`unit activate ID` 确认入槽后，用 `writer_preview`、`first_candidate` 或 `sole_title` 及 `actual_position` 对照本次结果 |
| `great-person history` | 核对[海军统帅](../units/UNIT_GREAT_ADMIRAL.md)的本方修正和逐舰启用的能力。缺少招募记录时可查匹配的本方修正，不能据此推断招募或退役经过 |
| `unit artifact-choices` | 核对[考古学家](../units/UNIT_ARCHAEOLOGIST.md)的出土、入藏与同馆名单。单人且馆藏不受其他变化影响时，`conditional_digs` 按空槽扣除本人的待选普通文物。多人共用 `museum_unreserved`，扣除待选预留且不分摊个人次数。满馆时 `removed_peers` 列出同次确认离场的其他同馆人 |
| `unit formations ID` | 查询候选搭档。若观察到成组事件且双人身份仍吻合，另列当前护卫和成组回合 |
| `city formation-production CITY UNIT_INFANTRY` | 查询生产和购买报价。用 `city train-formation CITY UNIT_INFANTRY corps production` 指定生产军团。只替换队首并核对编制与队尾，排队成功后仍需等待完工。参见[城市生产与购买](cities.md) |
| `unit mode-actions ID`、`unit scenario-actions ID` | 读取当前模式或情景提供的原生命令、条件和目标 |
| `city heroes CITY` | 读取已发现英雄、奉献项目和起源城市召回条件 |

## 遇到结果未知

同一会话里输入 `pending`，按返回的 `next_command` 核对原请求。提交后断连、切换回合、单位消失或事件缺失，都可能让结果暂时无法确认。不要换一个目标重试。已确认的动作再次下令，会被视为新的意图。
