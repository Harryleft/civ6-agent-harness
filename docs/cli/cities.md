# 城市生产与购买状态图

从 `city list` 取完整城市编号。多项队列会标出订单数和查看命令。用原生 ID 区分同名对象，静态知识卡用于查规则，当前许可和价格以本局查询为准。

## 调整生产

```mermaid
flowchart TD
    R[city queue 读取整队和版本] --> D{要改哪一项}
    D -->|追加或替换| I[核对项目、修复条件与地块]
    D -->|移动、交换或删除| P[核对位置与其他订单]
    I --> V{版本仍匹配且原生允许}
    P --> V
    V -->|否| N[未提交，读最新队列再决定]
    V -->|是| S[提交一次]
    S --> A{整队、编制与地块符合预期}
    A -->|不确定| U[保留原请求，仅复查]
    U --> A
    A -->|是| Q[排产已确认]
    Q --> T{新回合有完成证据}
    T -->|仅队首改变| X[仍待核对，可能切换或升级]
    T -->|有| Y[核对实物、库存或项目事件]
```

在同一次 `civ6 debug` 会话中操作。下表的 `CITY` 和 `REV` 分别替换为城市编号和最新的 `revision`。每行独立使用。位置从 1 开始，队首计入 8 项上限。

| 目的 | 命令 |
| --- | --- |
| 读队列、坐标、编制和版本 | `city queue CITY` |
| 追加建造者 | `city queue-append CITY UNIT_BUILDER --expect REV` |
| 替换第二项，保留队首和其余项目 | `city queue-replace CITY 2 DISTRICT_HOLY_SITE --x 21 --y 17 --expect REV` |
| 第三项移到第一位，中间项顺移 | `city queue-move CITY 3 1 --expect REV` |
| 首尾互换，示例队长为三 | `city queue-swap CITY 1 3 --expect REV` |
| 仅移除第二项 | `city queue-remove CITY 2 --expect REV` |

- `set-production` 使用独占模式，仅允许空队或单项。多项时返回 `QUEUE_REPLACEMENT_REQUIRED`。要改队首，用 `queue-replace CITY 1` 并指定项目和版本。
- 版本绑定本局、回合、城市和有序内容。收到 `STALE_QUEUE` 要重读并重新判断位置。收到 `QUEUE_HEAD_CHANGED` 表示队首与原生摘要不一致，暂缓编辑。确认未返回时先用 `pending`，按提示原样复查，保留原版本。
- 普通单位要求编制 0。军团或舰队为 1，军队或无敌舰队为 2。专门训练用 `city formation-production` 和 `city train-formation`，核对队首和保留的队尾。购买还要核对新增单位及扣款。

## 区域、奇观与维修

```mermaid
flowchart TD
    A[取得城市编号与地块] --> B{目标状态}
    B -->|新建| C[查候选地块及将被移除的资源或改良]
    B -->|已落位| D[区域按坐标匹配，奇观原址续建不传坐标]
    B -->|受损| E[查损坏、前置建筑、占领和洪灾]
    C --> F{本局选择}
    D --> F
    F -->|生产| G[复核开工条件并排队]
    E -->|允许维修| G
    E -->|暂不可修| H[保留拒绝原因，条件变化后重查]
    F -->|购买区域| I[按城市、区域、地块和币种报价]
    I --> J{可购买且负担得起}
    J -->|否或未知| H
    J -->|是| K[重新核对许可与价格，提交购买]
    K --> L{该城该地块区域已完成且扣款吻合}
    L -->|是| M[确认购买和区域编号]
    L -->|不确定| N[仅复查原单，避免重复扣款]
    G --> O[完工后独立核对完成或损坏解除]
```

| 目的 | 命令 |
| --- | --- |
| 选址或查看原址 | `city district CITY DISTRICT_HOLY_SITE` 或 `city wonder CITY BUILDING_EIFFEL_TOWER` |
| 查询指定地块金币价 | `city district-quote CITY DISTRICT_HOLY_SITE --x X --y Y --yield YIELD_GOLD` |
| 执行同一笔购买 | `city district-purchase CITY DISTRICT_HOLY_SITE --x X --y Y --yield YIELD_GOLD` |
| 查看修复项目与原因 | `city production CITY` 或 `city production CITY --item-type BUILDING --item BUILDING_MONUMENT` |

查信仰价和购买时均改用 `YIELD_FAITH`。即使价格和余额都已知，仍须核对 `can_purchase` 和地块许可。报价不锁价。单位和普通建筑仍用 `city buy`。维修使用生产入口，核对同城、原址和原生许可。区域归属冲突时不计入确定产出，缺失忠诚读数保留未知。

## 实机核验范围

《风云变幻》单人测试副本，苏美尔第 186 至 191 回合。测试额外授予总督头衔和金币，另在两座非成交城市尝试施加信仰购买修正。以下两个成交城市使用总督晋升路径。

| 场景 | 观察到的结果 |
| --- | --- |
| 基什的圣地 | 瑞娜晋升后，在 (22,14) 扣 640 金币，确认区域 2555942。同城信仰报价未获许可。 |
| 北雪平的圣地 | 莫克夏就任前，(15,21) 有报价但不可买。就任后扣 330 信仰，确认区域 2752553。两次购买分别重试均被拒。 |
| 乌鲁克的卫星和圣地 | 只把第二项圣地从 (21,18) 改到 (21,17)。第 189 回合卫星完成，圣地接续。第 191 回合核对新址区域 2687016 已完成。 |
| 乌尔的海军 | 购买海港后，私掠船舰队和无敌舰队依次替换队首，第二项建造者保留。 |
| 舒鲁帕克的港口与奇观 | 埃菲尔铁塔切换后可无坐标续建。蛮族占领港口时不可修，测试移开船只后港口维修可排入并调整顺序。未验证两项完工。 |
| 乌鲁克的纪念碑 | 人工设为受损，确认普通排产和队列替换。测试加速完成后损坏标记清除，队首读数冲突时拒绝编辑，其他城市仍可操作。 |

一般生产与购买的成功回执不证明后续收益。单次实机结果仅覆盖列出的对象和条件。参见[队列回归](../../tests/test_city_queue.py)、[区域购买回归](../../tests/test_district_purchase.py)和[排产回归](../../tests/test_set_city_production.py)。
