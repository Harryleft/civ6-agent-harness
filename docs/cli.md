# Civ6 CLI

用 `civ6 plan` 离线计算候选策略和最优性界限，或在已授权的同一调试会话中输入 `game decision --view plan` 获取只读建议。模型可以自行决定是否用 `--focus` 比较选项或用 `--previous-sequence` 核对变化。参见[按需比较](planning/README.md#按需比较)。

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
quit
```

实机操作在同一个 `civ6 debug` 会话中完成。写入后若没有收到结果，保留原会话，输入 `pending` 核对原请求。有 `next_command` 时按其提示继续。重开会话不会确认上一次写入。

## 登记本次新局的受信原件

在游戏里新建对局，从同一 debug 会话读取文明标识、种子和当前回合。保留一份独立原始存档，核对其 SHA-256，并将相同字节的文件放入游戏 `Saves/Single`。在终端登记时，将下面的参数替换成实测值。

```sh
civ6 checkpoint register-original "本次开局.Civ6Save" \
  --sha256 "$ORIGINAL_SHA256" --civilization CIVILIZATION_AZTEC \
  --seed "$OBSERVED_SEED" --turn "$OBSERVED_TURN"
```

登记校验文件指纹和存档中的回合，支持高级时代的首回合。相同参数可重复使用。登记后的文件名与原件字节受覆盖保护。登记本身不改变当前轮次。在主菜单的 debug 会话中使用 `save load "本次开局"`；原生读回文明、种子和回合均吻合后会建立新轮次，之后可以正常保存和恢复本轮检查点。正在进行的对局按已有 `game restart-run` 语义显式切换。历史存档按原有的 `--source-run` 和 `--sha256` 流程载入。
