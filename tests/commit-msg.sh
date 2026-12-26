#!/bin/sh
set -eu

root=$(cd "$(dirname "$0")/.." && pwd)
unset GIT_EDITOR $(git rev-parse --local-env-vars)
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
repo="$temp/Civ6 Git"
git init -q "$repo"
mkdir -p "$repo/.githooks" "$repo/scripts"
cp "$root/.githooks/pre-commit" "$root/.githooks/commit-msg" "$repo/.githooks/"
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
