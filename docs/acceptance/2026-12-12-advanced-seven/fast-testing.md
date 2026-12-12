# 后期复杂局面快速测试

在大哥伦比亚 T205（王子、联机速度）固定局面做了第一组对照。测试前后 CG4、CG660 均为 321 分、436.75 金，CG662 无未决请求。各组比较的字段不同，提速数字不能互换。

|任务|逐项基准|新方法|实测范围|
|---|---:|---:|---|
|140 张政策的可用性和原因|5419.25 ms|35.49 ms 中位数，约 152.7 倍|真实游戏读 11 批，每次都重新查询。最慢 46.19 ms，最快 32.52 ms|
|46 张可见候选的完整单查文本|1620.56 ms|含首次采集约 54.5 ms，约 29.7 倍|同一回合核对 46 份完整输出摘要。已有快照时回放约 0.70 ms|
|组合测试|无同口径旧基准|3840 次约 0.44 秒|生产 Lua、解析、渲染，原生 API 用测试替身|
|历史核查|无同口径旧基准|4548 条回执约 0.16 秒|校验原始行摘要，检查 915 张清单的数量与身份|

## 为什么能加速

单卡查询会遍历政策库来统计覆盖范围。连续查 140 张卡时，大部分遍历工作重复了 140 次。诊断脚本复用原查询中的判断条件，把本次遍历的每张卡视为查询目标，一次返回原生标识、可用性和原因。一次遍历内保留金币、信仰、通配符、已换卡和槽位限制的交互。完整说明文字仍由原接口提供。

基准从 CG178 第一条命令到 CG597 最后一条回执，连续读完全部 140 张。批量从 CG617 到 CG657，每次从命令记录计到结果，另计本地拆行和逐项对照时间。单查基准一轮，批量 11 轮，均复用已运行的调试会话。46 张可用、47 张未解锁、35 张过时、12 张当前无可添加槽位或已装配。11 批共 1540 条判断逐项一致。原生这局未出现未知值，另用 Lua 故障测试验证未知状态。完整文本基准采用 CG30–165 的工具调用耗时总和，快照为 CG27。

## 每轮执行次序

1. **先扫历史**。只读校验原始回执，核对城市、单位、城邦、间谍、商路和政策清单。将转移中的间谍纳入总数，等单位编号恢复再做身份检查。30 条历史政策数量异常都早于修复，作为待核对样本保留，按根因只登记一次。
2. **按状态变化选择样本**。优先抽取新状态组合，如议会新增槽位、政策支付币种变化、间谍转移后回归、同回合重新激活、胜利与本地阻塞同时出现。保留领袖、存档、时代、回合、对象编号与请求身份。相同状态的重复查询不增加缺陷数。
3. **组合与变形测试**。政策模型枚举 5 类卡、3 种槽位布局、2 种币种、2 种已换卡状态、4 个支付边界和 3 个布尔条件。1920 种输入各做全表与单查，检查候选身份、支付条件、可见性。对照真实单查结果，防止批量方案沿用同一错误。交易以原生完整报价指纹判断相同、改价或缺少可比条款。
4. **注入异常并复现**。CG27 的 58 行分别删除或复制，116 个输入都应被拒绝。重排合法行应保留语义。未知结果先核对原请求，禁止通过重发改变现场。保留最小失败条件和原生证据，先重现再修复。
5. **回到原局验收**。只批量读取同一时点的独立观察。换回合、改变游戏状态、重载或出现弹窗后重新采集。真实动作由模型在同一调试会话逐次决定。每次修复运行相关用例并提交 Git，一批修复完成后跑全量回归。分别统计独立根因、重复触发、受控故障和实机复现。

## 复跑

在仓库根目录执行。前四条使用已入库的样本或本地测试环境，后两条需要保留的本机原始日志。

```sh
.venv/bin/python tests/test_policy_properties.py
.venv/bin/python tests/test_policy_replay.py
.venv/bin/pytest -q tests/test_policy*.py tests/test_governance_json_wire.py tests/test_trade_progress.py tests/test_incoming_negotiation.py
.venv/bin/python tests/test_policy_batch.py
.venv/bin/python tests/test_policy_batch.py --verify .scratch/civ6/AdvancedSeven-20261212-CG/debug.jsonl
.venv/bin/python docs/acceptance/2026-12-12-advanced-seven/scan.py
```

第四条只输出一条只读诊断命令。复跑新局时先核对当前世界和回合，再在该局已授权的开发调试会话执行。用新日志的首条单查结果序号、连续单查数量、各批结果序号替换校验参数 `--first`、`--count`、`--batches`。扫描和校验工具均不发送游戏动作。

本次全量回归通过 3714 项，跳过 4 项，耗时 231.65 秒。随后补入的 5 项批量对照用例在专项回归中通过。所有结论限于所列输入和本局实测。整场推进、交易提交和独立缺陷发现率没有测出百倍加速。

## 五领域扩展

大哥伦比亚 T212–213 在同一局进行。新增外交、间谍、使者、三城生产、世界议会的联合采集。三座城市分别按完整编号 65536、131073、196610 处理。每次合并采集核对开始和结束时的文明、地图种子、玩家和回合。只读结果仍可能在同一回合改变。发生派遣、晋升、购买、移动、弹窗等状态变化时丢弃旧快照。

|任务|实机分查|实机批量中位数|实测倍数与证据|
|---|---:|---:|---|
|T213 三城已指定的 100 个单位和建筑能否生产|5783.61 ms|40.31 ms|143.47 倍。CN84–381 对照 CN451–491，11 轮各 100 个判断，范围 30.85–53.57 ms|
|同 100 项的完整结构化结果，含双币种价格、余额、资格、原因和进度|5783.61 ms|344.17 ms|16.80 倍。CN384–444，7 轮每轮三城，完整字段一致|
|T212 五领域七组，按行传输|621.04 ms|528.99 ms|1.17 倍。CM23–47 对照 CM51–91，11 轮|
|T212 五领域七组，合并文本传输|530.17 ms|421.21 ms|1.26 倍。CM99–123 对照 CM127–167，11 轮。所有原始行及解析结果一致|

资格快查从已有目标列表取完整编号和项目名称，复用项目的可建造规则，并核对商人容量。它不发现新项目，未知仍为未知。完整整城列表只比较当时可见的普通单位和建筑，不能代替指定隐藏项目、区域选址或维修的专项查询。两行生产对照都使用同一轮单查，未将返回字段较少的快查当作完整报价。计时从调试命令记录到最终回执，连续分查包括命令间隔。每轮分查基线各一次，未计入人工选点和存档恢复。测试期间后台也有本地回归在运行。

联合查询使用 InGame 的只读数据。使者库存和资格另以常规 city-state list 从界面与核心复核。议会实际处在休会期，覆盖现行决议、外交支持、费用和下一次会议时间。外交覆盖已知关系、修正、共同防御及可见行动，交易响应另走原生单次确认。没有自动批量提交游戏操作。

### 局部重放与跨时点检查

- CM 的合并文本拆包、逐行对照、解析并比较七组对象，101 次本地重复的中位数约 1.38 ms。只衡量已保存数据的复验成本，无法获得新局面。再按行删去或复制使者及生产明细，6 + 426 + 420 + 480 共 1332 个受控反例约 51 ms 检完。均在解析阶段拒绝。
- CL260.txt 保留修复前的完整原生响应。针对同一数据分别改变父子顺序、玩家身份、间谍操作、议会费用和会期等条件，先用失败用例复现再修复。该旧样本没有城市尾行，离线测试显式补入已知计数，CM 的真实复验直接读取新版原生尾行。
- domain-transitions.json 为五个时点的相关行，生产只提取邪教徒。用原始日志验证时先校验各回执哈希、解析完整清单再提取。覆盖同回合派遣和消费、跨回合间谍换号与新增、阿玛妮生效、议会倒计时、三城共同涨价和单城占位。固定时点仅用于重放，不能指导下一次实际下单。

### T223 议会后的五领域联查

CT60、CT137 核对大哥伦比亚 T223，379 分、1519.5625 金，CT62 和 CT139 无未决请求。会前到会后的动作逐次确认。联合采集只读，CT66–90 为七次分查，CT94–134 为 11 次联合读取。所有原始行和解析结果逐项相同。[CT94 快照](CT94.txt)保留议会复盘、在役和被俘间谍、三位外交对象、六座城邦及三城生产清单。

|工作|实测耗时|适用范围|
|---|---:|---|
|七项分查合计|560.21 ms|外交 66.92，间谍 61.27，使者 87.17，议会 97.10，三城 78.56、92.93、76.26。毫秒数单独取整|
|七项联合读取|445.88 ms|11 轮中位数，实时读取约 1.26 倍|
|解包、逐行对照、解析并比较七组对象|1.354 ms|101 次本地中位数，约为分查速度的 414 倍，未计首次采集。重跑时计时有波动|
|删行与重复行回归|61.01 ms|同一快照 1424 个变体全部拒绝。外交 118、间谍 10、使者 16、议会 10、三城 426、434、410|

旧版 CT57 逐一删除或复制 JSON 内记录，外交漏检 59 次删除和 56 次复制，间谍和议会各漏检 3 次删除。新版核对原生行数。议会 10 个变体只覆盖 JSON 里的五行，个人票据另以 CT27 的请求令牌与 CT157 的真实复盘关联。单独替换目标、删去目标、使用其他令牌、移除提案，分别检验计分不符、未知、未知和不影响决议计分。每次换回合、投票或改变局面后都要重新采集。这里没有测得整局推进或独立问题发现速度提高 100 倍。

### T227 同盟到期和重建

同盟到期后、重新宣友前，CY147–171 分查合计 614.84 ms。CY175–215 的 11 次联合读取中位数 456.81 ms，实时读取约 1.35 倍。每次均校验相同世界、回合、原始行与七组解析对象。首次 101 次本地重放中位数 1.471 ms，约 418 倍，增加字段校验后重测 1.582 ms，约 389 倍。删除和重复行合计 1450 个，重测 62.66 ms。两种计时不能用来推断独立问题发现速度。

重新建立同盟后另取 CY251。保持总数、行序与其他字段不变，每次只替换一个值，逐一调用实际解析器。保留原生空值约定，先验证未修改的响应可以通过。无效输入必须走 ValueError，意外的 KeyError 等单列为失败。第一轮 1290 个反例，第二轮再加入 275 个工期、购买力与缺价反例。最终共 1565 个，外交 69、间谍 10、使者 12、世界议会 8、三城分别 486、504、476，耗时约 275 ms。每次运行计时会波动。只把不同失效原因计入主表。

### T227–231 九个时点的交叉验证

[间谍与同盟变化](domain-overlap.json)以 CY175、CY251、DA61、DA74、DA116、DA171、DA343、DA421、DA449 为准。完整日志先验证摘要，按同一世界、每个回合与城市编号分别解析，再只保留间谍生产相关行。每次更改局面后重新读取。回放验证同盟和共同防御、瓦莱塔平票与宗主、议会倒计时和零余额、俘虏不变、在途间谍换号、新人复用旧槽位以及每城独立成本与进度。T231 两座城成本升至 225，首都仍为 187，不能按项目名跨城复用价格。测试只约束这次观测，不推断所有局面都满足这些数值。

### 复跑入口

仓库根目录执行。第一条可单独离线运行，后续比对需要对应机器的原始日志。CM 和 CT 的命令文本按当时 Git 版本核对，解包到临时目录即可，不改动当前源码。

```sh
.venv/bin/pytest -q tests/test_domain_batch.py tests/test_domain_transitions.py tests/test_production_batch.py tests/test_import_boundary.py
.venv/bin/python tests/test_domain_transitions.py
CM=.scratch/civ6/AdvancedSeven-20261212-CM/debug.jsonl
CN=.scratch/civ6/AdvancedSeven-20261212-CN/debug.jsonl
CT=.scratch/civ6/AdvancedSeven-20261212-CT/debug.jsonl
CY=.scratch/civ6/AdvancedSeven-20261212-CY/debug.jsonl
snapshot=$(mktemp -d)
git archive 850da9ac src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 --verify "$CY" --first 147
.venv/bin/python tests/test_domain_invariants.py
v223=$(mktemp -d)
git archive 650f82ec src tests | tar -x -C "$v223"
PYTHONPATH="$v223/src" .venv/bin/python "$v223/tests/test_domain_batch.py" 65536 131073 196610 --verify "$CT" --first 66
snap=$(mktemp -d)
git archive 5bbeefbc src tests | tar -x -C "$snap"
PYTHONPATH="$snap/src" .venv/bin/python "$snap/tests/test_domain_batch.py" 65536 131073 196610 --verify "$CM" --unpacked --first 23
PYTHONPATH="$snap/src" .venv/bin/python "$snap/tests/test_domain_batch.py" 65536 131073 196610 --verify "$CM" --first 99
snapshot=$(mktemp -d)
git archive 11e7101b src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_production_batch.py" "$CN" --batches 451 455 459 463 467 471 475 479 483 487 491
```

新局按当时城市编号运行 test_domain_batch.py，去掉 --verify 参数只生成调试命令。--section 可指定 diplomacy、spies、envoys、congress 或 production_城市编号进行分查。test_production_batch.py 省略 --batches 时从先前的结构化查询生成本局候选的只读命令。两个脚本均不主动连接游戏。处理未决请求后，才在当前已授权的调试会话采集。

### T231–250 后期交叉验证

用 13 个时点核对三城间谍训练报价、驻地、外交关系、城邦宗主和议会倒计时，再用 8 个时点跟踪任务目标、逃离、无编号在途、重新编号、晋升和再次派遣。新增 [扩编样本](domain-missions.json) 和 [逃离样本](domain-escape.json)。加上之前 14 个时点，共 35 个时点。原始七组读数先按当时的完整城市编号校验，入库时只投影指定的生产条目。投影数据不能用来推断整座城市的选择总数。

同一回合内至少在任务前后、交易前后、选择逃离路线前后分别取样。T247 时代分在选择路线前后从 33 变为 34，若只取回合开始的快照会漏掉当回合的奖励。T249 两次观察之间同一人从首都晋升并转入在途。身份核验结合原生编号、驻地所属玩家、经验、等级和在途记录。实际操作始终用最新的完整编号。

只用仓库样本运行以下命令。直接执行 tests/test_domain_transitions.py 另需本机原始日志，可逐项核对证据摘要和投影内容。

```sh
.venv/bin/pytest -q tests/test_domain_transitions.py tests/test_domain_batch.py tests/test_domain_invariants.py
```

最终运行时版本的一轮等行数反例检查覆盖外交 69、间谍 10、使者 12、议会 8、三城生产 1466，共 1565 个，耗时 291.06 毫秒。它测量已有样本的本地反例筛查，未计入实机采集时间。这些输入不单独增加问题数。

## 埃及四城、三位交易对象和世界议会

一次取外交关系、间谍、使者、议会、四城生产、三方交易，共 11 组。保留原生世界标识与回合号，逐组比较原始行和解析对象。跨组核对玩家、同盟、支持度、金币、净收入和城市购买余额。交易城市按所属玩家和城市编号识别。每次回放固定一个真实时点，混入其他回合的经济、议会或生产记录时应检出相互矛盾的读数。仅凭余额相同无法证明所有字段都新鲜。

|埃及 T213 同局采集方式|11 次分查累计|11 次联查的单次中位数|分查耗时除以联查耗时|
|---|---:|---:|---:|
|DJ31–115 命令行文本|795.55 ms|909.79 ms|0.87 倍|
|DJ118–181 JSON 入口|754.40 ms|512.91 ms|1.47 倍|

DJ27、75、151 原始文本相同。两组分查各测一轮，联查各重复 11 次，耗时从命令进入调试会话起到结果记录为止。两种入口发送同一份只读 Lua。原生未决操作期间保留现有门禁，DL548 在待确认回合下被拒，议会记录用专用查询核对。

DJ151 的 101 次本地解包、解析和全量比较中位数一次约 2.3 ms，相比重新分查约 330 倍。该指标不含实机采集，不能用于推算新局速度或发现独立问题的速度。一次删行和复制筛查约 88 ms，共 2136 个变体。DJ151、DL156、499、521、588、613 六个时点分别检出 2136、2136、2134、2114、2120、2120 个变体，共 12760 个，重复症状不另计缺陷。仓库保留前两个时点全帧，后四个时点记录核验摘要与间谍生产相关行。完整原始帧保留在本机调试目录。

在仓库根目录用以下命令复核。本机原始日志供前两项以及跨时点脚本使用，pytest 只需仓库样本。

```sh
# DJ 按原始命令逐字符验证，需要当时的查询构造器
snapshot=$(mktemp -d)
git archive 357fdc5c src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 262147 --partners 1 2 3 --first 31 --verify .scratch/civ6/AdvancedSeven-20261212-DJ/debug.jsonl
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 262147 --partners 1 2 3 --first 118 --json-call --verify .scratch/civ6/AdvancedSeven-20261212-DJ/debug.jsonl
.venv/bin/python tests/test_domain_transitions.py
.venv/bin/pytest -q tests/test_domain_batch.py tests/test_domain_transitions.py tests/test_deal_inventory.py tests/test_trade_progress.py
```

将现行 tests/test_deal_inventory.py 和 tests/test_trade_progress.py 放进 493abab7 导出的隔离源码副本，使用下列筛选条件比较。旧版 66 项失败、2 项通过，修复版 68 项通过。隔离测试用真实状态机和 Lua 解释器，原生回调由测试注入。实机经历另见 README 中的回执编号。

```sh
.venv/bin/pytest -q tests/test_deal_inventory.py tests/test_trade_progress.py -k 'test_deal_inventory or repeat_evaluation or inspect_refusal or compares_original or resource or silently_replace'
```

## 埃及 T229–251 的十二项联查和跨时点冲突检测

在外交、间谍、使者、议会、四城生产、三个交易对象之外，加入本方商路清单。DP230–263 逐项采集一次，共 909.63 ms。DP266–296 独立采集 11 次，每次与分查逐行、逐字段匹配，中位数 564.25 ms，实机读取加速 1.61 倍。原始输入只读，遇到待确认请求沿用原生专用查询。DP 的 11 个时点共筛查 23540 个删行及复制变体，DQ 的 10 个时点筛查 20202 个，DR25 为 2034 个。

[跨时点测试](../../../tests/test_domain_splices.py)使用 DP 和 DQ 的 15 份真实记录，城市生产只保留间谍候选，其他分区保留该时点内容。逐对互换一个发生变化的分区，包括同回合不同操作之间的记录。原始 15 份记录先独立检查，保留 2414 个替换案例。测试核对交易与外交关系、议会支持度、生产报价与余额，以及可归还俘虏与实际持有关系。没有假设所有俘虏都可以交易。

- 对照组每次解析完整组合并重算全部约束。优化组只解析每个原始时点一次，记下共享字段和持有关系，按替换方向检查受影响约束。两组都计入解析原始记录，交替执行各 3 次，比较中位数。加载样本文件、实机采集和过回合均在计时外。
- 首次 814.9 ms 降至 6.2 ms，约 130 倍。再次 835.5 ms 降至 5.9 ms，约 143 倍。逐例结果一致，1688 组存在冲突，726 组无法由当前约束判定。未断言这些组合在游戏中真实出现，不能把冲突数加到独立问题数。
- 单字段另测 12 个变体，旧版漏掉 11 个，按约束归并为 265–271。跨时点和单字段检查均只在本地改动样本，未把异常数据写入游戏。没有测得实机整局或发现独立问题提速 100 倍。

```sh
snapshot=$(mktemp -d)
git archive ba26cd03 src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 262147 --partners 1 2 3 --first 230 --json-call --routes --verify .scratch/civ6/AdvancedSeven-20261212-DP/debug.jsonl
.venv/bin/python tests/test_domain_transitions.py
.venv/bin/python tests/test_domain_splices.py
.venv/bin/pytest -q tests/test_domain_{batch,transitions,splices,invariants}.py
```

## 印度尼西亚的十项联查

同一局面联查外交、间谍、使者、世界议会、三座城市的生产、刚果交易选项、本国商路与总督。遇到回合未决、外交暂停、议会投票或其他待确认操作，先通过专用命令确认原请求。以下脚本只读取本地回执。采集新局时去掉 --verify 和 --first，并依据当前城市和外交对象生成命令，交给同一调试会话执行。

|对照项目|基线|本次实测|含义|
|---|---:|---:|---|
|DV18–45 与 DV48–78，T218|10 项分查共 771.28 ms|11 次合查中位 490.02 ms，1.57 倍|每次均读取真实游戏，分区原文和解析值相同|
|26 个时点，5898 个跨时点替换|逐次解析 2548.2 ms|复用 13.7 ms，185.91 倍|本地重放。第二轮 2527.3 ms 和 13.7 ms，184.91 倍，按未取整数值计算|
|8 个后续实机时点|独立保留 DV140–529 中的 8 次读数|首都同时训练第三名间谍，两名在执行任务|核对真实新组合，无提速推断|

[跨领域检查](../../../tests/test_domain_interactions.py)把 26 个实机时点的 10 个分区逐对替换，保留方向，排除内容不变的替换。两组均先解析原始数据并核对共同事实。对照组每次重算，优化组对相同分区只解析一次，替换时只检查受影响的关系。两种方法交替各三轮，以中位数比较，逐个比较返回的冲突和未见搭配。城市生产只投影间谍、军医、开拓者和建造者。计时不含采集、加载文件、实际过回合及人工判断问题。

- 3080 组共享事实冲突，如两个窗口的支持度或余额不同。它们是故意拼接的记录。
- 1780 组出现未见的两项特征组合，供挑选实机行动。1038 组各对特征都曾出现，整体可达性尚未证明。未见组合也可能只由新的成本等单项数值产生。
- 第一版复用耗时 36.8 ms，约 69.90 倍。缓存相同输入并限制重查范围后达到上表速度。未测得真实整局或独立问题发现速度提高 100 倍。

```sh
snapshot=$(mktemp -d)
git archive 08afdd4a src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 --partners 2 --routes --governors --json-call --first 18 --verify .scratch/civ6/AdvancedSeven-20261212-DV/debug.jsonl
.venv/bin/python tests/test_domain_transitions.py
.venv/bin/python tests/test_domain_interactions.py
.venv/bin/pytest -q tests/test_domain*.py
```

## 印度尼西亚 T226–250 的跨领域验证

[新增的 38 个时点](domain-indonesia-flood.json)来自同一世界的实机记录，包含重载分支和同回合不同操作。每个样本保留原始回执行的 SHA-256。先校验完整读数，再投影到有关的生产条目。早期样本的条目集合不同，分开计时，以免把未采集的项目误判为失去生产资格。

1. 每次修改局面后重新查询。只复用世界、回合和内容都已核对的读数做本地重放。
2. 将一个时点的完整分区换到另一个时点，保留替换方向，跳过原文相同的替换。完整重算版每次重新解析全部分区。快速版缓存相同分区的解析值，仅检查替换影响的共享事实。
3. 外交关系和交易共同核对交战、联盟、文明身份。交易、议会和城市报价共同核对外交支持及余额。商路和生产按全部商人数检查容量，包含尚未上路的空闲商人。满员不能再买或训练，未满员也可能因其他原因受阻。
4. 特征组合另外记录所有接触对象、各城邦使者与宗主、间谍任务与驻地、商路两端、总督、议会结果、分城生产投入及维修坐标。未出现过的组合用于安排实机验证。人为混合产生的矛盾只用于检验检测器。

|对照范围|逐项基线|优化后|结论|
|---|---:|---:|---|
|DY133–193，T238 实机十项|758.75 ms|524.98 ms|1.45 倍，11 次合查逐项相同|
|EB33–93，T244 实机十项|711.70 ms|510.62 ms|1.39 倍，11 次合查逐项相同，另注入 1,820 次删行或重复|
|新增 38 个时点的 12,050 次替换|5714.8 ms|26.3 ms|217.58 倍，7,462 个共享事实冲突，3,479 个含新组合，1,109 个仅含已见组合|
|早期 26 个时点的 5,898 次替换|2451.5 ms|15.3 ms|160.38 倍|
|埃及 2,414 次替换|804.7 ms|5.9 ms|136.46 倍|

后三行均在本地交替执行各 3 次，按未取整中位数计算，逐项比较完整输出。计时包含解析，不含读取文件、游戏采集和过回合。没有测得实机过回合或独立问题发现速度提升 100 倍。

复现时，实机指令逐字比对需要生成时的 Git 版本和本机原始日志。提交中的时点样本可以脱离原始日志运行 pytest 及跨时点对照。

```sh
.venv/bin/python tests/test_domain_interactions.py --late
.venv/bin/python tests/test_domain_interactions.py
.venv/bin/python tests/test_domain_splices.py
.venv/bin/python tests/test_domain_transitions.py
for pair in f169bb73:DY:133 9d75c7df:EB:33; do
    revision=${pair%%:*}
    suffix=${pair#*:}
    snapshot=$(mktemp -d)
    git archive "$revision" src tests | tar -x -C "$snapshot"
    PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 --partners 2 --routes --governors --json-call --first "${pair##*:}" --verify ".scratch/civ6/AdvancedSeven-20261212-${suffix%:*}/debug.jsonl"
done
```

## 马里双模式的队列核对

新增 `--queues` 将每座城市的原生当前队列与城市生产候选放入同一条只读查询。队列未知时保留未知，不能从候选列表反推当前项目。[20 个实机时点](domain-mali-queues.json)覆盖同回合切换、占用导致停工、复工、首次训练间谍、前往布鲁塞尔和世界博览会投票。三位对手均未接触，本组不读取其交易条件。

EC633–693 在 T166 的十项分查共 779.04 ms，11 次合查中位 553.21 ms，实机 1.41 倍。删除或重复记录共 1548 个反例，全部检出。其中 8 个针对 3 座城市的队列主行与城市计数，未将可选城市附加信息纳入这一项。

```sh
snapshot=$(mktemp -d)
git archive c7d2093d src tests | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/src" .venv/bin/python "$snapshot/tests/test_domain_batch.py" 65536 131073 196610 --routes --governors --queues --json-call --first 633 --verify .scratch/civ6/AdvancedSeven-20261212-EC/debug.jsonl
```
