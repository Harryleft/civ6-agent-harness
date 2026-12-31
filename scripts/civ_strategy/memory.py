import argparse
import json
from pathlib import Path

from civ_mcp._runtime_helpers import loads_strict
from civ_mcp.planning.search import integer, require

from . import journal, record
from .trace import trace


NAMES = {
    "science": "科技", "defense": "防御", "disruption": "干扰",
    "UNIT_CROSSBOWMAN": "弩手", "UNIT_SPEARMAN": "枪兵", "UNIT_HEAVY_CHARIOT": "重型战车",
    "UNIT_CHINESE_CROUCHING_TIGER": "虎蹲炮", "PROJECT_ENHANCE_DISTRICT_CAMPUS": "学院项目",
    "PROJECT_LAUNCH_EXOPLANET_EXPEDITION": "启动系外行星探索", "PROJECT_TRAIN_ASTRONAUTS": "训练宇航员",
    "nothing": "空闲", "QUEUE_CURRENT_ITEM_UNKNOWN": "项目未知",
    "keep": "维持", "defer": "待核", "revise": "改线", "close": "结案",
}
TRIGGERS = {
    "war": "交战", "accelerating": "对手提速", "slip": "预计完工后移",
    "blocked": "目标受阻", "late": "工期超限", "no_margin": "无余量", "rival": "竞争者变化",
    "missing_prerequisite": "前置缺证", "review_due": "复核到期", "milestone_due": "里程碑到期",
    "revise": "战略修订", "clock_missing": "期限缺证",
}


def name(value):
    return NAMES.get(value, value) if value is not None else "未知"


def _last(transcript):
    with transcript.open("rb") as stream:
        stream.seek(0, 2)
        end = stream.tell()
        size = 2048
        while True:
            stream.seek(max(0, end-size))
            data = stream.read()
            require(data.endswith(b"\n"), "Incomplete log")
            if size >= end or data.count(b"\n") > 1:
                return integer(loads_strict(data.splitlines()[-1].decode())["sequence"], 1)
            size *= 2


def _alerts(rows, notes, turn):
    result = []
    active = {n["parent"] or n["id"]: n for n in notes}
    for key, note in active.items():
        if note["verdict"] == "close":
            continue
        reasons = []
        if note["due"] is not None and turn >= note["due"]:
            reasons.append(f"T{note['due']} 到期")
        if note["verdict"] == "defer":
            reasons.append("尚待核实")
        for row in rows:
            if row["sequence"] <= note["sequence"]:
                continue
            for event in row["state"].get("events", []):
                if event in TRIGGERS:
                    reasons.append(f"#{row['sequence']} {TRIGGERS[event]}")
        if reasons:
            result.append(dict(parent=key, reasons=reasons))
    return result


def _recovery(view):
    if view["terminal"]:
        mode = "stop"
    elif view["pending"]:
        mode = "reconcile"
    elif view["execution_preview"]:
        mode = "await_command"
    elif view["turn"] != view["state"]["turn"]:
        mode = "observe"
    elif view["alerts"]:
        mode = "review"
    else:
        mode = "resume"
    proposals = []
    for step in view["solver"]["first_decisions"]:
        if not step["group"].startswith("city:") or not step["choice"].startswith("produce:"):
            continue
        city = int(step["group"].split(":")[1])
        item = step["choice"].split(":")[-1]
        requests = [o["request"] for o in view["orders"] if o["advice"] == view["advice"]
                    and o["city"] == city and o["item"] == item]
        proposals.append(dict(city=city, item=item, advice=view["advice"], requests=requests))
    return dict(mode=mode, unresolved=[r["request"] for r in view["pending"]], proposals=proposals)


def guidance(view):
    recovery = view["recovery"]
    mode = recovery["mode"]
    if mode == "stop":
        return "已终局，停止游戏操作，保留未核销的回执。"
    if mode == "reconcile":
        refs = [f"#{r['request']} " + ("已提交" if r.get("submitted") else "提交状态待核") for r in view["pending"]]
        return "、".join(refs) + "。只核查原请求，禁止重发或另下新单。"
    if mode == "await_command":
        cmd = view["execution_preview"]
        stage = f"已见参数预演 #{cmd['preview']}，" if cmd["preview"] is not None else ""
        return (f"#{cmd['command']} 已输入城市 {cmd['city']} 的{name(cmd['item'])}排产命令。"
                f"{stage}提交尚未确认。先等原命令返回并核对回执，勿重发。")
    if mode == "observe":
        return "已换回合，先读取新局面并重新求解。"
    parts = ["先复核原承诺。"] if mode == "review" else []
    for step in recovery["proposals"]:
        requests = "、".join(f"#{n}" for n in step["requests"])
        status = f"已见请求 {requests}，核对回执再行动" if requests else "本次建议后未见对应请求"
        parts.append(f"#{step['advice']} 建议城市 {step['city']} 生产{name(step['item'])}，{status}。")
    return "".join(parts)


def restore(transcript, ledger, notes=None, through=None, *, note=None, policy=None, before_note=False):
    transcript, ledger = Path(transcript), Path(ledger)
    if through is None:
        through = _last(transcript)
    integer(through, 1)
    rows = list(record.verify(transcript, ledger, policy, through=through))
    status = trace(transcript, rows, through)
    row = rows[-1]
    if note is not None:
        require(not before_note, "Cannot append in a pre-decision view")
        require(notes is not None and Path(notes).resolve() not in (transcript.resolve(), ledger.resolve()),
                "Choose a separate decision journal")
        require(not status["terminal"] and not status["pending"] and through == row["sequence"] == _last(transcript),
                "Declare only at the latest ready advice, before acting")
        journal.add(notes, rows, note)
    elif notes is not None:
        require(Path(notes).is_file(), "Missing journal")
    history = journal.entries(notes, rows, through - int(before_note))
    linked = set()
    for order in status["orders"]:
        matches = [n for n in history if n["sequence"] == order["advice"] and n["city"] == order["city"]
                   and n["item"] == order["item"] and n["verdict"] in (None, "revise")]
        decision = matches[0] if len(matches) == 1 and matches[0]["id"] not in linked else None
        order["declaration"] = decision and decision["id"]
        if decision:
            linked.add(decision["id"])
        due = decision and decision["due"]
        end = order["completed_turn"]
        order["completion_delta"] = end - due if end is not None and due is not None else None
    changes = []
    for r in rows:
        state = r["state"]
        events = [TRIGGERS[e] for e in state.get("events", []) if e in TRIGGERS]
        if events:
            changes.append(dict(sequence=r["sequence"], turn=state["turn"], events=events,
                                route=state["intent"]["route"], reason=state["intent"]["reason"]))
    view = dict(**status, through=through, scope=row["scope"], state=row["state"], advice=row["sequence"],
                solver=row["solver"], declarations=history, changes=changes,
                alerts=_alerts(rows, history, status["turn"]))
    view["recovery"] = _recovery(view)
    return view


def current(view):
    state, obs = view["state"], view["observation"]
    intent = state.get("intent")
    facts = [f"已确认 T{view['turn']}。"]
    if obs:
        cities = "，".join(f"{c['name']}{name(c['item'])}" + (f"余{c['remaining']}回合" if c["remaining"] else "")
                          for c in obs["cities"])
        facts.append(f"最近观察 #{obs['sequence']} T{obs['turn']}，{cities}。")
        if obs["wars"] is not None:
            facts.append("交战方" + "、".join(obs["wars"]) + "。" if obs["wars"] else "未交战。")
    if intent:
        facts.append(f"#{view['advice']} 策略主线{name(intent['route'])}，备选{name(intent['fallback'])}，"
                     f"目标{intent['milestone']}。")
    if view["terminal"]:
        facts.append(f"已终局 #{view['terminal']['sequence']}，停止操作。")
        return "".join(facts)
    for req in view["pending"]:
        if "observed_turn" in req:
            facts.append(f"观测到 T{req['observed_turn']}，尚未确认。")
        facts.append(f"#{req['request']} {req['tool']} 未决，按 {req['next_command']} 核查原请求，勿重新下令。")
    return "".join(facts)


def describe(order):
    text = f"T{order['turn']} {name(order['item'])} #{order['request']}"
    text += f"→#{order['sequence']} " if order["sequence"] else " "
    if order.get("confirmation_sequence"):
        text += f"后续 #{order['confirmation_sequence']} "
    text += "已确认" if order["native"] == "confirmed" else order["native"]
    if order["readback"]:
        result = {True: "回读一致", False: "回读不符", None: "队列未知"}[order["readback_match"]]
        text += f"，#{order['readback']} {result}"
        if order["readback_match"] and order.get("remaining"):
            text += f"余{order['remaining']}回合"
    else:
        text += "，无同回合回读"
    if order["completed_sequence"]:
        text += f"，T{order['completed_turn']} #{order['completed_sequence']} 完工"
    return text


def reminders(view):
    state = view["state"]
    race = state.get("race", {})
    eta = race.get("deadline")
    launch = race.get("launch_scenario", {}).get("launch")
    if eta is not None:
        yield f"预计{race['rival']}还有{eta}回合抵达。"
        if launch is not None and launch >= eta:
            yield f"时间冲突，单是启动工程就需{launch}回合，复核干预方案。"
    if (path := state.get("path")) and path.get("slack") is not None:
        yield f"当前里程碑余量{path['slack']}回合，不代表整条路线。"
    for alert in view["alerts"]:
        yield f"待复核 {alert['parent'][:8]}，" + "、".join(alert["reasons"]) + "。"
    for order in view["orders"]:
        if order["match"] is False and order["expected"]:
            yield f"#{order['request']} 与求解建议不同，请核对选择依据。"


def handoff(view):
    parts = []
    move = view["transition"]
    if move and move["unresolved"]:
        parts.append(f"过回合 #{move['unresolved']['request']} 一度未决，#{move['sequence']} 确认进入T{move['end']}。")
    intent = view["state"].get("intent")
    if intent:
        parts.append(f"策略依据为{intent['reason']}。{intent['reconsider']}。")
    active = {n["parent"] or n["id"]: n for n in view["declarations"]}
    for key, n in active.items():
        if n["verdict"] != "close":
            expected = n["expected"].removeprefix("预计").strip()
            parts.append(f"{key[:8]} {n['choice']}，{n['reason']}。预计 {expected}。{n['reconsider']}。")
    parts.extend(reminders(view))
    for order in reversed(view["orders"][-3:]):
        detail = describe(order) + "。"
        if len("".join(parts)) + len(detail) > 320 and order is not view["orders"][-1]:
            break
        parts.insert(0, detail)
    return "".join(parts) or "当前没有更早的订单和选择声明。"


def markdown(view):
    run, branch, version, civ, seed, player = view["scope"]
    lines = [f"# {view['state']['ours']} · T{view['turn']} 决策日志", "",
             f"{version} · {civ} · 种子 {seed} · 玩家 {player} · 会话 `{run}` · 换局 #{branch} · 截至 #{view['through']}",
             "", "## 接手摘要", "", guidance(view), "", current(view), "", handoff(view), "", "## 战略与建议", ""]
    lines.extend(f"- T{c['turn']} #{c['sequence']} {'、'.join(c['events'])}。{name(c['route'])}，{c['reason']}"
                 for c in view["changes"])
    solver = view["solver"]
    steps = [f"{s['group']} {s['choice']}" for s in solver["first_decisions"]]
    lines.extend(["", f"最近一次求解 #{view['advice']}，{solver['status']}。{'、'.join(steps) or '无首单'}。"
                  "只代表当时建议，操作前须核对当前局面。", "", "## 选择与复核", ""])
    if not view["declarations"]:
        lines.append("未记录主动声明。不能从执行结果反推选择理由。")
    for n in view["declarations"]:
        key = n["parent"] or n["id"]
        due = f"T{n['due']}" if n["due"] is not None else "未定"
        lines.extend([f"### T{n['turn']} · {n['level']} · {key[:8]} · {name(n['verdict']) if n['verdict'] else '决定'}",
                      "", f"#{n['sequence']} {n['choice']}。{n['reason']}", "",
                      f"备选为{'、'.join(n['alternatives']) or '未记录'}。预期为 {n['expected']}。"
                      f"复核时间 {due}，{n['reconsider']}。", ""])
    lines.extend(["## 生产回执与效果", ""])
    for o in view["orders"]:
        link = (o["declaration"] or "未记录选择")[:8]
        delta = o["completion_delta"]
        timing = "" if delta is None else ("按期完工。" if not delta else f"相对原定回合偏差 {delta:+d}。")
        lines.append(f"- 城市 {o['city']} · {link} · {describe(o)}。{timing}"
                     f"建议 #{o['advice']}，" + {True: "一致", False: "不同或无对应建议", None: "无法比较"}[o["match"]])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="本局决策声明、复核和只读交接")
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--through", type=int)
    parser.add_argument("--before-note", action="store_true", help="只读，排除截止帧当帧的主动声明")
    parser.add_argument("--note", type=loads_strict)
    parser.add_argument("--format", choices=("markdown", "brief", "json"), default="markdown")
    args = parser.parse_args()
    view = restore(args.transcript, args.ledger, args.journal, args.through, note=args.note, before_note=args.before_note)
    if args.format == "json":
        print(json.dumps(view, ensure_ascii=False))
    elif args.format == "brief":
        print(guidance(view), current(view), handoff(view), sep="\n")
    else:
        print(markdown(view), end="")


if __name__ == "__main__":
    main()
