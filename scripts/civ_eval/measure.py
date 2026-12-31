import re
from collections import Counter
from itertools import pairwise

FIELDS = dict(
    cities="城数",
    population="人口",
    science="科研",
    culture="文化",
    income="净收入",
    gold="国库",
    production="城市总产能",
    military="军力",
    faith="信仰余额",
    score="分数",
    units="单位",
    techs="科技数",
    ports="宇航中心",
    vp="远征进度",
    religion="创立宗教占多数的文明数",
)
RELIGIONS = dict(
    CONFUCIANISM="儒家思想", ORTHODOXY="东正教", ISLAM="伊斯兰教", TAOISM="道教"
)
PROJECTS = dict(
    EARTH_SATELLITE="地球卫星",
    MOON_LANDING="登月",
    MARS_BASE="火星殖民",
    EXOPLANET_EXPEDITION="系外行星探索",
)
SPACE = re.compile(
    r"^  ([^:\n]+): (\d+)/(\d+) VP \| (\d+) techs \| (\d+) spaceports \| native progress/turn ([\d.]+)",
    re.M,
)
RANKS = re.compile(
    r"^  ([^:\n]+): score (\d+) \| (\d+) cities \| science ([\d.]+) \| culture ([\d.]+) \| gold ([+\d.-]+) \| military (\d+)",
    re.M,
)


def panels(text):
    nations = {}
    for name, vp, limit, techs, ports, speed in SPACE.findall(text):
        nations[name] = dict(
            vp=int(vp),
            limit=int(limit),
            techs=int(techs),
            ports=int(ports),
            speed=float(speed),
        )
    for name, score, cities, science, culture, income, military in RANKS.findall(text):
        nations.setdefault(name, {}).update(
            score=int(score),
            cities=int(cities),
            science=float(science),
            culture=float(culture),
            income=float(income),
            military=int(military),
        )
    return nations


def observed(row, religion, ours):
    name, text, turn = row["tool"], row["result"], row["turn"]
    outcome = row.get("outcome") or {}
    data = outcome.get("data") or {}
    if (
        data.get("provisional")
        or outcome.get("status") in ("unknown", "blocked", "error")
        or text.startswith("Provisional")
    ):
        return {}
    result = {}
    if name == "get_game_snapshot" and outcome.get("status") == "ready":
        raw = data["data"]
        info = raw["overview"]
        if info["turn"] != turn or raw["identity"]["turn"] != turn:
            return {}
        result = dict(
            cities=info["num_cities"],
            units=info["num_units"],
            gold=info["gold"],
            score=info["score"],
            income=info["gold_per_turn"],
            science=info["science_yield"],
            culture=info["culture_yield"],
            faith=info["faith"],
        )
        if len(raw["cities"]) == info["num_cities"]:
            result.update(
                population=sum(c["population"] for c in raw["cities"]),
                production=sum(c["production"] for c in raw["cities"]),
            )
    if (
        name == "get_game_overview"
        and data.get("turn") == turn
        and text.startswith(f"Turn {turn}/")
    ):
        values = re.search(
            r"Gold: ([\d.-]+) \(([+\d.-]+)/turn\).*?Science: ([\d.]+) \| Culture: ([\d.]+) \| Faith: ([\d.]+)",
            text,
        )
        if values:
            result.update(
                zip(
                    ("gold", "income", "science", "culture", "faith"),
                    map(float, values.groups()),
                )
            )
        for key, value in re.findall(r"(Score|Cities|Population|Units): (\d+)", text):
            result[key.lower()] = int(value)
    if name == "get_cities":
        count = re.match(r"(\d+) cities:", text)
        details = re.findall(r"\(pop (\d+)\) at \([^\n]+? Prod ([\d.]+) Gold ", text)
        if count and len(details) == int(count[1]):
            result.update(
                cities=len(details),
                population=sum(int(p) for p, _ in details),
                production=sum(float(n) for _, n in details),
            )
    if name == "get_diplomacy":
        own = re.search(r"Military: \d+ vs our (\d+)", text)
        if own:
            result["military"] = int(own[1])
    if name == "get_victory_progress":
        result.update(
            {k: v for k, v in panels(text).get(ours, {}).items() if k in FIELDS}
        )
    if name == "get_religion_spread" and religion:
        match = re.search(
            rf"^  {re.escape(religion)}: majority in (\d+)/\d+", text, re.M
        )
        if match:
            result["religion"] = int(match[1])
    return {k: round(v, 2) for k, v in result.items() if v is not None}


def is_query(tool):
    return tool.startswith(("get_", "search_")) or tool == "list_saves"


def event_rows(row, leader):
    name, text = row["tool"], row["result"]
    if name == "end_turn":
        for line in text.splitlines():
            line = line.strip(" ->!")
            loss = re.match(r"City (.+?) was lost", line)
            project = re.search(r"finished building PROJECT_LAUNCH_(\w+)", line)
            if loss:
                yield "失城", loss[1], line
            if "向" in line and "宣战" in line and leader in line and len(line) < 100:
                yield "宣战", line, line
            if "成功掠夺了" in line and "宇航中心" in line:
                yield "破坏回报", line.split(" — ")[-1], line
            if "成功偷走科技提升" in line:
                yield "窃取回报", line.split(" — ")[-1], line
            if project:
                yield "项目完成", PROJECTS.get(project[1], project[1]), line
            elif "卫星进入轨道" in line:
                yield "项目完成", "地球卫星", line
    if name == "found_religion" and text.startswith("RELIGION_FOUNDED|"):
        faith = text.split("|")[1].removeprefix("RELIGION_")
        yield "创教", RELIGIONS.get(faith, faith), text
    if name == "spy_action" and row["params"].get("action") == "DISRUPT_ROCKETRY":
        yield (
            "间谍派遣",
            "破坏火箭研究"
            if text.startswith("SPY_ASSIGNMENT_STARTED")
            else "未确认派出",
            text,
        )
    if name == "set_city_production" and text.startswith("PRODUCING|"):
        target = text.split("|")[1]
        if target == "DISTRICT_SPACEPORT" or target.startswith("PROJECT_LAUNCH_"):
            project = target.removeprefix("PROJECT_LAUNCH_")
            yield (
                "航天订单",
                PROJECTS.get(
                    project, "宇航中心" if target == "DISTRICT_SPACEPORT" else target
                ),
                text,
            )


def measure(game, rows):
    if not rows:
        return
    ours, leader = game["player"].split("·", 1)
    leader = leader.split("（")[0]
    events = []
    checks = []
    signals = {}
    points = {}
    status = Counter()
    codes = Counter()
    text_codes = Counter()
    frequency = Counter()
    last_seen = {}
    religion = None
    for index, row in enumerate(rows, 1):
        turn, name, text = row["turn"], row["tool"], row["result"]
        point = points.setdefault(
            turn, dict(turn=turn, sec=row["sec"], first=index, v={}, source={}, calls=0)
        )
        point["calls"] += 1
        frequency[name] += 1
        outcome = row.get("outcome") or {}
        if not is_query(name):
            status[outcome.get("status", "untyped")] += 1
        if outcome.get("code"):
            codes[outcome["code"]] += 1
        if not outcome and (match := re.match(r"ERR:([A-Z_]+)", text)):
            row["textCode"] = match[1]
            text_codes[match[1]] += 1
        for kind, label, proof in event_rows(row, leader):
            key = (kind, label)
            seen = last_seen.get(key, -100)
            last_seen[key] = turn
            if kind in {"宣战", "破坏回报", "项目完成"} and turn - seen <= 1:
                continue
            if kind == "创教":
                religion = label
            events.append(
                dict(
                    turn=turn,
                    sec=row["sec"],
                    i=index,
                    kind=kind,
                    label=label,
                    proof=proof[:250],
                )
            )
        if name == "end_turn" and game["winner"] and "space race observed" in text:
            match = re.search(
                re.escape(game["winner"])
                + r": space race observed \| (\d+) completed spaceport\(s\) \| (\d+)/(\d+) VP .*?completed milestones (\d+)",
                text,
            )
            if match:
                for anchor, met, title in (
                    ("port", int(match[1]) > 0, "已建成宇航中心"),
                    ("four", int(match[4]) >= 4, "已完成四个里程碑"),
                    ("positive", int(match[2]) > 0, "远征进度大于零"),
                ):
                    if met and anchor not in signals:
                        event = dict(
                            turn=turn,
                            sec=row["sec"],
                            i=index,
                            kind="回合提示",
                            label=game["winner"] + " · " + title,
                            proof=match[0],
                        )
                        signals[anchor] = event
                        events.append(event)
        if name == "get_victory_progress" and text.startswith("=== VICTORY PROGRESS"):
            nations = panels(text)
            checks.append(
                dict(
                    turn=turn,
                    sec=row["sec"],
                    i=index,
                    nations=nations,
                    handoff=row.get("handoff"),
                )
            )
        if row.get("handoff") is not None:
            continue
        values = observed(row, religion, ours)
        for field, value in values.items():
            if field in point["v"] and point["v"][field] != value:
                point.setdefault("earlier", {}).setdefault(
                    field, [point["v"][field], point["source"][field]]
                )
            point["v"][field] = value
            point["source"][field] = index
    stable = [c for c in checks if c["handoff"] is None]
    turns = sorted({c["turn"] for c in stable})
    quiet = max(
        (b - a - 1 for a, b in pairwise([game["start"] - 1, *turns, game["end"] + 1])),
        default=0,
    )
    winner = game["winner"]
    milestones = {}
    if winner:
        for check in stable:
            rival = check["nations"].get(winner, {})
            for mark, fields in (("port", ("ports",)), ("flight", ("speed", "vp"))):
                if mark not in milestones and any(rival.get(f, 0) > 0 for f in fields):
                    milestones[mark] = check["turn"]
    series = list(points.values())
    religions = {r["turn"] for r in rows if r["tool"] == "get_religion_spread"}
    coverage = {k: sum(k in p["v"] for p in series) for k in FIELDS}
    stats = dict(
        calls=len(rows),
        queries=sum(n for t, n in frequency.items() if is_query(t)),
        statuses=status,
        codes=codes,
        textCodes=text_codes,
        frequency=frequency,
        monitor=len(turns),
        religion=len(religions),
        longest=quiet,
        gaps=[b - a for a, b in pairwise(turns)],
        milestones=milestones,
        coverage=coverage,
        runtime=round(rows[-1]["time"] - rows[0]["time"], 2),
        toolSeconds=round(sum(r["duration_ms"] for r in rows) / 1000, 2),
        files=len({r["ref"].split(":")[0] for r in rows}),
        startTime=rows[0]["timestamp"],
        endTime=rows[-1]["timestamp"],
    )
    game.update(
        stats=stats, events=events, checks=checks, series=series, signals=signals
    )
