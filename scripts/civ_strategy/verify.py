import json
from hashlib import sha256
from pathlib import Path

from civ_mcp.planning.search import require
from scripts.civ_learn.review import SAVE, SHA

from . import defense, memory, recall
from .audit import audit


ROOT = Path(__file__).resolve().with_name("level07")
SEEDS = (20261230, 20261231, 20270101)
SCORES = {"pilot": [4, 0, 5], "live": [15, 16, 17], "new": [5, 12, 6]}
ANSWERS_SHA256 = "2d1186047a0d325ff81bf702f59463eff669bda42f142a08a7e3eb8251a79ef9"


def verify_answers():
    archive = sha256()
    results = {}
    for name, scores in SCORES.items():
        data = (ROOT / f"{name}.json").read_text(encoding="utf-8")
        items = recall.questions(data)
        require(len(items) == 7, f"{name}: expected seven questions")
        fingerprint = sha256(data.encode()).hexdigest()
        constrained = name != "pilot"
        counts = {arm: dict(total=0, valid=0, correct=0) for arm in "ABC"}
        for seed in SEEDS:
            path = ROOT / f"{name}-{seed}.jsonl"
            text = path.read_text(encoding="utf-8")
            archive.update(text.encode())
            jobs = recall.schedule(items, seed)
            for job, row in zip(jobs, map(json.loads, text.splitlines()), strict=True):
                item, arm, order, prompt = job
                payload = dict(model="qwen3-8b", messages=[dict(role="user", content=prompt)], seed=seed,
                               temperature=0, max_tokens=16, stream=False, cache_prompt=False,
                               chat_template_kwargs={"enable_thinking": False})
                if constrained:
                    payload["grammar"] = "root ::= [ABCD]"
                request = sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
                letter = row["raw"].strip()
                valid = row["finish_reason"] == "stop" and letter in list("ABCD")
                choice = order["ABCD".index(letter)] if valid else None
                correct = choice == item["answer"]
                expected = dict(id=item["id"], arm=arm, order=order, answer=item["answer"], choice=choice,
                                valid=valid, correct=correct, request_sha256=request, questions_sha256=fingerprint,
                                seed=seed, max_tokens=16, model="qwen3-8b")
                require(row.get("constrained", False) is constrained and all(row[k] == v for k, v in expected.items()),
                        f"{path.name}: invalid response for {item['id']} {arm}")
                counts[arm]["total"] += 1
                counts[arm]["valid"] += valid
                counts[arm]["correct"] += correct
        require(all(c["total"] == 21 for c in counts.values()) and
                [c["correct"] for c in counts.values()] == scores, f"{name}: score mismatch")
        results[name] = counts
    require(archive.hexdigest() == ANSWERS_SHA256, "Archived answer files changed")
    return results


def verify_session():
    files = ROOT / "debug.jsonl", ROOT / "defense-23.jsonl", ROOT / "decisions.jsonl"
    run = audit(*files[:2], "S1", 180, SHA)
    require(run == json.loads((ROOT / "live-audit.json").read_text(encoding="utf-8")),
            "Archived audit differs from recomputed evidence")
    require(run["save"] == SAVE and run["end"] == 189 and run["last_sequence"] == 267 and run["censored"]
            and len(run["decisions"]) == 23 and len(run["orders"]) == 4
            and all(o["native"] == "confirmed" and o["match"] and o["readback_match"] for o in run["orders"]),
            "Invalid S1 branch or production evidence")
    modes = {137: "await_command", 139: "resume", 193: "reconcile", 221: "reconcile",
             232: "observe", 262: "await_command", 264: "resume"}
    for n, mode in modes.items():
        view = memory.restore(*files, through=n, policy=defense.policy)
        require(view["recovery"]["mode"] == mode, f"#{n}: expected {mode}")
        if mode == "await_command":
            preview = view["execution_preview"]
            require(preview["command"] == n-1 and preview["preview"] == n and not view["pending"]
                    and not view["recovery"]["proposals"][0]["requests"], f"#{n}: invalid preview")
        elif mode == "resume":
            order = view["orders"][-1]
            require(order["sequence"] == n and order["native"] == "confirmed" and order["readback"] is None
                    and order["completed_turn"] is None, f"#{n}: invalid acknowledgement")
        elif mode == "reconcile":
            require(view["recovery"]["unresolved"] == [{193: 192, 221: 213}[n]]
                    and view["pending"][0]["submitted"] is True, f"#{n}: missing pending request")
    final = memory.restore(*files, through=267, policy=defense.policy)
    require(len(final["declarations"]) == 8 and all(o["declaration"] for o in final["orders"])
            and [(o["readback"], o["completed_sequence"], o["completed_turn"]) for o in final["orders"]]
            == [(56, 63, 183), (73, 132, 185), (142, 257, 189), (267, None, None)],
            "Invalid order history or completion evidence")
    return modes


if __name__ == "__main__":
    print(json.dumps(dict(answers=verify_answers(), recovery=verify_session()), indent=2))
