# Civ6 CLI

首次使用请看[安装与连接](installation.md)。在仓库根目录运行以下命令可查看当前版本的命令和参数。

```sh
uv run --locked civ6 --help
uv run --locked civ6 debug --help --json
```

要离线熟悉会话，运行 `uv run --locked civ6 debug --offline`，然后逐行输入以下命令。

```text
help
help city
city list --help
help game
game plan --help
quit
```

实机操作在同一个 `civ6 debug` 会话中完成。写入后若没有收到结果，保留原会话，输入 `pending` 核对原请求。有 `next_command` 时按其提示继续。重开会话不会确认上一次写入。

## 同一会话中的局面工具

| 命令 | 用途 |
| --- | --- |
| `game snapshot` | 查看当前玩家的快照 |
| `game decision --include research` | 读取决策事实和研究选项，不启动求解器 |
| `game plan --focus tech --nodes 2000` | 重新读取局面，在本地比较可选科技 |
| `game plan --focus city:65536` | 比较指定城市的生产选择，请换成本局的城市 ID |
| `city queue 65536` | 查看生产队列与版本，编辑时保留其他订单 |
| `city district 65536 DISTRICT_CAMPUS` | 先看学院候选地块，再用 `city district-quote` 按币种核价 |
| `spy status` | 读取间谍名册、去向、任务和可用名额 |
| `spy history` | 查看当前分支里的派遣、逃脱、晋升、被俘和结算证据 |
| `spy plan` | 列出可选任务，给出估值后比较多人分配方案 |

模型可自行决定是否求解和采纳。查看返回事件的 `plan` 字段，默认按较早完成评分。求解器不提交操作。离线复算使用 `civ6 plan 文件路径`，参数见[按需比较](planning/README.md#按需比较)。

[城市生产与购买状态图](cli/cities.md)说明如何按原生 ID 诊断生产前置条件、协调跨城项目、核对供电收益，以及确认队列、区域选址、购买与维修。

在[单位状态图](units/README.md)里按单位查行动条件、失败分支和结果。命令用法见[单位查询、行动与确认](cli/units.md)。

间谍专用命令把结果放在 `spy_lifecycle`。见[间谍状态、换俘和历史回放](cli/spies.md)，包含如何区分下令、任务结算和人员去向。

## 登记本次新局的受信原件

新建对局后，在同一 debug 会话运行 `game snapshot`。将 `tool_result` 的 `result.content[0].text` 解析为 JSON，确认 `status` 为 `ready`。从快照的 `data` 读取 `overview.civilization_type`、`identity.seed` 和 `identity.turn`。`--seed` 填游戏种子，误填地图种子会导致读档身份校验失败。

保留一份独立原始存档，核对其 SHA-256，并将相同字节的文件放入游戏 `Saves/Single`。在终端登记时，将下面的参数替换成实测值。

```sh
uv run --locked civ6 checkpoint register-original "本次开局.Civ6Save" \
  --sha256 "$ORIGINAL_SHA256" --civilization "$OBSERVED_CIVILIZATION" \
  --seed "$OBSERVED_GAME_SEED" --turn "$OBSERVED_TURN"
```

登记校验文件指纹和存档中的回合，支持高级时代的首回合。相同参数可重复使用。登记后的文件名与原件字节受覆盖保护。登记本身不改变当前轮次。在主菜单的 debug 会话中使用 `save load "本次开局"`；原生读回文明、种子和回合均吻合后会建立新轮次，之后可以正常保存和恢复本轮检查点。正在进行的对局按已有 `game restart-run` 语义显式切换。历史存档按原有的 `--source-run` 和 `--sha256` 流程载入。
