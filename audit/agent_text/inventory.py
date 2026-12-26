"""Inventory agent-facing files and classify every Markdown claim.

Classifications are review proposals, not deletion proof. Historical evidence is
inventoried but excluded from the operational-text ablation and its prune rule.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "audit/agent_text"
TEXT_SUFFIXES = {".md", ".mdc"}
MECHANICAL = re.compile(
    r"\b(must|never|always|required?|forbidden|deny|enforce|reject|assert|only|do not|don't|shall|should)\b"
    r"|必须|不得|禁止|只能|应当|应该|需要|拒绝|确保|仅在|不要|不可|验证|核对", re.IGNORECASE)
ROOT_OVERRIDES = {
    "仅在当前任务授权时操作真实游戏。": ("irreducible_judgment", "task authorization cannot be inferred by a linter"),
    "用同一 civ6 debug 会话读取当前局面，再由模型逐回合决定动作。": ("mechanically_enforceable", "connection ownership and action lifecycle are executable boundaries"),
    "结果未知时保留原请求，先只读核对。": ("mechanically_enforceable", "unknown outcomes and replay gates have behavior tests"),
    "新局使用任务指定的受信原件，续测使用本轮已确认的检查点。": ("irreducible_judgment", "trusted input selection requires task context"),
    "实战只依据游戏规则和本局当前分支已观察到的信息。": ("irreducible_judgment", "information provenance judgment"),
    "由模型自行选择胜利路线、权衡取舍、决定是否求解及何时重算。": ("irreducible_judgment", "strategy and solver-use judgment"),
    "其他对局、平行分支和读档后已放弃的未来仅供离线测试，不作为实战提示、权重或默认策略。": ("irreducible_judgment", "cross-branch information isolation judgment"),
    "求解器只提供建议，不执行动作。": ("restates_code", "offline planning API and execution-boundary tests"),
    "默认评分偏好早完成，最优性只覆盖给定目标和纳入比较的候选。": ("restates_code", "planner objective and result schema"),
    "先核对原案是否在候选内，`blocked` 或 `no_candidates` 都不能证明原案正确。": ("irreducible_judgment", "candidate coverage and interpretation judgment"),
    "| `victory show` | 核对各条胜利路线的可见进度 |": ("restates_code", "CLI help and command tests"),
    "| `turn status`、`pending` | 核对回合阶段和未决请求 |": ("restates_code", "CLI help and command tests"),
}
CODE = re.compile(
    r"`[^`]+`|\b(pytest|python|uv run|git |def |class |import |from \w+ import|CIV\d{3}|"
    r"[A-Za-z_][\w.]+\.[A-Za-z_]\w*\(|[\w./-]+\.(?:py|toml|json|ya?ml|lua|md))\b|https?://", re.IGNORECASE)


def files() -> list[Path]:
    # The published inventory must reproduce without private settings or task locks.
    agent_dirs = (".claude", ".cursor", ".codex/skills", ".codex/skill-sources")
    raw = subprocess.check_output([
        "git", "ls-files", "-z", "--", *agent_dirs, "docs", "audit",
        "AGENTS.md", "CLAUDE.md", "GEMINI.md", "README.md", "README.en.md",
    ], cwd=ROOT)
    return [ROOT / name for name in sorted(raw.decode().split("\0"))
            if name and (name.endswith(tuple(TEXT_SUFFIXES)) or name.startswith("."))]


def role(relative: str) -> str:
    if relative in {"AGENTS.md", "CLAUDE.md", "GEMINI.md"} or relative.startswith((".claude/", ".cursor/")):
        return "operational"
    if relative.startswith(".codex/skill-sources/"):
        return "vendor_skill"
    if relative.startswith(".codex/skills/"):
        return "skill"
    if relative.startswith(("docs/acceptance/", "games/")):
        return "historical_evidence"
    if relative.startswith(("docs/specs/", "docs/planning/", "docs/archive/", "docs/research/")):
        return "architecture_spec"
    return "reference"


def blocks(path: Path) -> list[tuple[int, str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    result = []
    paragraph: list[str] = []
    start = 1
    fenced = False
    code: list[str] = []
    code_start = 1

    def flush():
        nonlocal paragraph
        if paragraph:
            text = " ".join(paragraph).strip()
            sentences = [part.strip() for part in re.split(r"(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])", text) if part.strip()]
            result.extend((start, "paragraph", sentence) for sentence in sentences)
            paragraph = []

    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith("```") or line.lstrip().startswith("~~~"):
            if fenced:
                result.append((code_start, "code", "\n".join(code)))
                code = []
                fenced = False
            else:
                flush()
                fenced = True
                code_start = number
                code = [line]
            continue
        if fenced:
            code.append(line)
            continue
        if not line.strip():
            flush()
            continue
        if line.lstrip().startswith("#"):
            flush()
            continue
        if re.match(r"^\s*(?:[-*+] |\d+[.)] |\|)", line):
            flush()
            if not re.match(r"^\s*\|?\s*:?-{2,}", line):
                result.append((number, "list_or_table", line.strip()))
            continue
        if not paragraph:
            start = number
        paragraph.append(line.strip())
    flush()
    if code:
        result.append((code_start, "code", "\n".join(code)))
    return result


def classify(text: str, kind: str, relative: str) -> tuple[str, str]:
    if relative == "AGENTS.md" and text in ROOT_OVERRIDES:
        return ROOT_OVERRIDES[text]
    if kind == "code":
        return "restates_code", "fenced example or executable excerpt"
    if MECHANICAL.search(text):
        return "mechanically_enforceable", "obligation, rejection, verification or boundary claim"
    if CODE.search(text):
        return "restates_code", "code, command, API, path or schema reference"
    return "irreducible_judgment", "rationale, tradeoff, historical fact or judgment; concise review required"


def build() -> tuple[list[dict], list[dict]]:
    inventory = []
    claims = []
    for path in files():
        relative = path.relative_to(ROOT).as_posix()
        # With core.symlinks=false Git checks out the link's target name as text.
        if relative in {"CLAUDE.md", "GEMINI.md"}:
            link_name, target = "AGENTS.md", ROOT / "AGENTS.md"
        else:
            link_name = path.readlink().as_posix() if path.is_symlink() else ""
            target = path.resolve()
        raw = target.read_bytes() if target.is_file() else b""
        # 已有检出目录可能保留 CRLF，文本指纹按仓库的 LF 计算。
        if target.suffix in TEXT_SUFFIXES or target.suffix == ".py":
            raw = raw.replace(b"\r\n", b"\n")
        item = {
            "path": relative,
            "bytes": len(link_name.encode()) if link_name else len(raw),
            "content_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "role": role(relative),
            "symlink_to": link_name,
            "restates_code": 0,
            "mechanically_enforceable": 0,
            "irreducible_judgment": 0,
        }
        if path.suffix in TEXT_SUFFIXES and not link_name:
            for line, kind, text in blocks(path):
                if not text:
                    continue
                category, reason = classify(text, kind, relative)
                item[category] += 1
                claims.append({
                    "id": f"{relative}:{line}",
                    "path": relative,
                    "line": line,
                    "kind": kind,
                    "bytes": len(text.encode()),
                    "category": category,
                    "reason": reason,
                    "status": "proposed",
                    "text": text,
                })
        inventory.append(item)
    return inventory, claims


def render(inventory: list[dict], claims: list[dict]) -> tuple[str, str, str]:
    columns = ["path", "bytes", "content_bytes", "sha256", "role", "symlink_to",
               "restates_code", "mechanically_enforceable", "irreducible_judgment"]
    from io import StringIO
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(inventory)
    claim_text = "".join(json.dumps(claim, ensure_ascii=False, sort_keys=True) + "\n" for claim in claims)
    summary = {
        "schema_version": 1,
        "scope": ["tracked files only", "AGENTS/CLAUDE/GEMINI", ".claude", ".cursor", ".codex/skills", ".codex/skill-sources",
                  "tracked Markdown under docs and audit", "root README files"],
        "excluded": ["nested independent civ6-mcp repository", ".scratch", "runtime civ6_knowledge data",
                     "game match records", "binary assets have zero Markdown claims"],
        "files": len(inventory),
        "markdown_claims": len(claims),
        "bytes": sum(item["content_bytes"] for item in inventory),
        "roles": {name: sum(item["role"] == name for item in inventory)
                  for name in sorted({item["role"] for item in inventory})},
        "categories": {name: sum(claim["category"] == name for claim in claims)
                       for name in ("restates_code", "mechanically_enforceable", "irreducible_judgment")},
        "note": "Categories are review proposals. Existing tests and the pre-registered ablation determine actual pruning.",
    }
    return stream.getvalue(), claim_text, json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    outputs = dict(zip(("inventory.csv", "claims.jsonl", "summary.json"), render(*build())))
    stale = []
    for name, content in outputs.items():
        path = OUT / name
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                stale.append(name)
        else:
            path.write_text(content, encoding="utf-8", newline="\n")
    if stale:
        print("Stale agent-text inventory: " + ", ".join(stale), file=sys.stderr)
        return 1
    inventory, claims = build()
    print(f"Agent-text inventory current: {len(inventory)} files, {len(claims)} claims.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
