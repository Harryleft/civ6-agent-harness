#!/bin/sh
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
unset GIT_EDITOR $(git rev-parse --local-env-vars)
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
repo="$temp/Civ6 Git"
git init -q "$repo"
mkdir -p "$repo/.githooks" "$repo/scripts"
cp "$root/.githooks/pre-commit" "$root/.githooks/commit-msg" "$root/.githooks/check-unit-docs" "$repo/.githooks/"
cp "$root/scripts/runtime_lint.py" "$repo/scripts/"
cd "$repo"
git config user.name "Civ6"
git config user.email "civ6@example.invalid"
git config commit.gpgSign false
git config core.hooksPath .githooks

accept() {
    git commit -q --allow-empty "$@" 2>error || { cat error >&2; exit 1; }
}

reject() {
    expected=$1
    shift
    before=$(git rev-parse HEAD)
    if git commit -q --allow-empty "$@" 2>error; then
        printf '误放行 %s\n' "$*" >&2
        exit 1
    fi
    grep -qF "$expected" error || { cat error >&2; exit 1; }
    test "$before" = "$(git rev-parse HEAD)"
}

for kind in 功能 修复 重构 文档 测试 构建 维护 回退; do
    accept -m "${kind}：校验 CLI 回合编号" -m "保留 Runtime 的 ID。" -m "Co-authored-by: Tester <test@example.invalid>"
    test "$(git log -1 --format=%s)" = "${kind}：校验 CLI 回合编号"
done
printf '%s\n' '通过 8 类中文标题、技术标识和 Git 署名'
accept -m '测试：核实回合回放' -m '- `run_turns`' -m 'python -m pytest tests/test_runtime_lint.py' -m 'Fixes #774'
printf '文档：补充存档说明\r\n\r\n保留原始标识 `遊戲`。\r\n' >message
accept -F message
printf 'sample\n' >sample
git add sample
git -c core.commentChar=';' -c core.editor=true commit -q -e -v -m "维护：核对编辑器提交" 2>error || { cat error >&2; exit 1; }
test "$(git log -1 --format=%B)" = "维护：核对编辑器提交"
printf '%s\n' '通过技术引用、命令、工单、CRLF、编辑器注释和差异清理检查'
reject 提交标题 -m "fix: replay"
reject 提交标题 -m "更新：调整回合报告"
reject 提交标题 -m "修复: 校验回合"
reject 提交标题 -m "修复：  "
reject 标题须用 -m "修复：fix CLI replay"
reject 正文第 -m "文档：补充示例" -m "中文说明" -m "Change the report"
reject 繁体字 -m "修复：讀取存檔"
reject 繁体字 -m "功能：保存回合" -m "新增檔案"
reject 繁体字 -m "修复：修正遊戲閃退"
reject 标题须用 -m "修复：Fix failure in the game on 中文 Windows"
reject 正文第 -m "文档：补充示例" -m "Fixes: Update all movement checks"
printf '%s\n' '通过 11 次拒绝检查，失败均未改动 HEAD'
printf 'from civ_mcp.connection import GameConnection\nconn = GameConnection()\n' >scripts/probe.py
git add scripts/probe.py
reject CIV601 -m "测试：验证原有运行时检查"
printf 'conn = None\n' >scripts/probe.py
git add scripts/probe.py
accept -m "测试：验证两道检查共同生效"
test "$(git show HEAD:scripts/probe.py)" = 'conn = None'
printf '%s\n' '通过 pre-commit 与 commit-msg 联合检查'

mkdir -p docs/units src/civ_mcp/lua
page=docs/units/UNIT_ARCHER.md
catalog=docs/units/README.md
source=src/civ_mcp/lua/units.py
printf '1 个单位，图册有 2 个状态和 1 条转移。\n001 [弓箭手](UNIT_ARCHER.md)\n' >"$catalog"
cat >"$page" <<'UNIT'
```mermaid
flowchart TD
    s0(["等待"])
    s1["已确认"]
    s0 -->|"结果回读"| s1
```
[units.py](../../src/civ_mcp/lua/units.py)
UNIT
printf 'state = 1\n' >"$source"
git add "$catalog" "$page" "$source"
cp "$page" original
sed 's/| s1$/| s2/' original >"$page"
accept -m '文档：暂存图有效且工作区仍在修改'
grep -qF 'README.md' error
git add "$page"
cp original "$page"
reject '未声明的状态 s2' -m '测试：工作区修复不能替代暂存版本'
sed '/s1\[/d' original >"$page"
git add "$page"
reject '未声明的状态 s1' -m '测试：缺少终点'
sed '/s1\[/p' original >"$page"
git add "$page"
reject '重复声明状态' -m '测试：重复声明'
printf '无状态图\n' >"$page"
git add "$page"
reject '缺少完整的 Mermaid' -m '测试：缺图'
sed '/s1\[/a\
    s2["结果未知"]
' original >"$page"
git add "$page"
reject '状态数' -m '测试：目录统计过期'
cp original "$page"
printf '001 [弓箭手](UNIT_MISSING.md)\n' >"$catalog"
git add "$page" "$catalog"
reject '不存在的 UNIT_MISSING' -m '测试：错误的单位链接'
git show HEAD:"$catalog" >"$catalog"
printf '另见 [侦察兵](UNIT_SCOUT.md)\n' >>"$catalog"
cp original docs/units/UNIT_SCOUT.md
git add "$catalog" docs/units/UNIT_SCOUT.md
reject '未收录' -m '测试：文内提及不能替代目录条目'
git rm --cached -q docs/units/UNIT_SCOUT.md
git show HEAD:"$catalog" >"$catalog"
printf 'state = 2\n' >"$source"
git add "$catalog" "$source"
accept -m '修复：核对状态图引用和项目说明提示'
grep -qF 'UNIT_ARCHER.md' error
grep -qF 'README.md' error
printf '测试独立改动\n' >sample
git add sample
accept -m '测试：无关改动无需同步图册'
if grep -qF '提示：' error; then cat error >&2; exit 1; fi
printf '%s\n' '通过暂存区隔离、缺图、重复与悬空状态、过期统计、失效链接和按需提示检查'
