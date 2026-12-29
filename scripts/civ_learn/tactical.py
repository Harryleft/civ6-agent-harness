import hashlib
import inspect
import math
import re
from pathlib import Path

from civ_mcp.planning import digest, optimize
from civ_mcp.planning.turn import checked

from .production import BOW, CAMPUS, CHARIOT, POOL, SPEAR, TIGER, situation


def fingerprint():
    return hashlib.sha256(
        Path(__file__).read_bytes()
        + (repr(POOL) + inspect.getsource(situation)).encode()
    ).hexdigest()


def distance(a, b):
    dy = a["y"] - b["y"]
    dx = a["x"] - a["y"] // 2 - b["x"] + b["y"] // 2
    return max(abs(dx), abs(dy), abs(dx + dy))


def terrain(city, area):
    ring = {}
    center = False
    for line in area.splitlines():
        match = re.match(r"  \((\d+),(\d+)\): (\w+)", line)
        if not match:
            continue
        x, y = int(match[1]), int(match[2])
        radius = distance(city, dict(x=x, y=y))
        if radius == 0:
            center = "[CITY_CENTER]" in line
        if radius == 1:
            ring[x, y] = match[3]
    if not center or len(ring) != 6:
        raise ValueError("Incomplete defensive ring")
    mountains = sum(t.endswith("_MOUNTAIN") for t in ring.values())
    water = sum(t in ("COAST", "OCEAN") for t in ring.values())
    return dict(mountains=mountains, land=6 - mountains - water, water=water)


def assess(data, state, area):
    (city,) = data["cities"]["cities"]
    ring = terrain(city, area)
    rivals = {
        p["player_id"]: p
        for p in data["diplomacy"]
        if p["has_met"]
        and (
            p["is_at_war"]
            or p["diplomatic_state"] in {"WAR", "DENOUNCED", "UNFRIENDLY"}
        )
    }
    denounced = any(
        p["diplomatic_state"] == "DENOUNCED"
        and any(distance(city, c) <= 8 for c in p["visible_cities"])
        for p in rivals.values()
    )
    outmatched = (state["rival"] or 0) >= 2.5 * max(1, state["strength"])
    local = []
    for enemy in data["threats"]:
        d = distance(city, enemy)
        if (
            d > 4
            or enemy["owner_id"] not in rivals
            or max(enemy["combat_strength"], enemy["ranged_strength"]) <= 0
        ):
            continue
        kind = enemy["unit_type"]
        fast = any(
            t in kind for t in ("CAVALRY", "HORSEMAN", "KNIGHT", "COSSACK", "TANK")
        )
        siege = any(
            t in kind for t in ("CATAPULT", "TREBUCHET", "BOMBARD", "ARTILLERY")
        )
        reach = 2 if siege or enemy["ranged_strength"] > 0 else 1
        eta = max(0, math.ceil((d - reach) / (4 if fast else 2)))
        local.append(
            dict(
                unit=kind,
                owner=enemy["owner_id"],
                distance=d,
                eta=eta,
                siege=siege,
                fast=fast,
                war=rivals[enemy["owner_id"]]["is_at_war"],
            )
        )
    incoming = [t for t in local if t["war"]]
    eta = min((t["eta"] for t in incoming), default=None)
    breached = (
        state["hp"] < city["garrison_max_hp"] or state["wall"] < city["wall_max_hp"]
    )
    contact = bool(city["attack_targets"] or incoming or (state["war"] and breached))
    exposed = ring["mountains"] < 6
    if contact and (exposed or breached or city["attack_targets"]):
        level, window, target = "siege", 3 + (eta or 0), 10
    elif state["war"]:
        level, window, target = "war", 6 if exposed else 10, 9 if exposed else 5
    elif exposed and (
        (denounced and outmatched) or len(local) >= 2 or any(t["siege"] for t in local)
    ):
        level, window, target = "mobilize", 10, 7 if outmatched else 4
    elif exposed and local:
        level, window, target = "watch", 15, 2 if state["wall"] else 3
    else:
        level, window, target = "quiet", 20, 0
    defenders = sorted(
        u["unit_type"]
        for u in data["units"]
        if u["combat_strength"] > 0 and distance(city, u) <= 3
    )
    return dict(
        level=level,
        window=window,
        target=target,
        defenders=defenders,
        ring=ring,
        denounced=denounced,
        breached=breached,
        outmatched=outmatched,
        local=local,
        eta=eta,
    )


def utility(item, army, risk):
    level = risk["level"]
    need = risk["target"] - len(army)
    if item == CAMPUS:
        return 6 if level in ("war", "siege") or need > 0 else 55
    if level in ("war", "siege"):
        fast = any(t["fast"] for t in risk["local"])
        return (85 if need > 0 or level == "siege" else 24) + {
            SPEAR: 8 if fast else 3,
            CHARIOT: 1,
            TIGER: 2,
            BOW: 2,
        }[item]
    if need <= 0:
        return 2
    if item == BOW and army.count(BOW) < 4:
        return 180
    if item == TIGER and TIGER not in army:
        return 135
    return {SPEAR: 65, CHARIOT: 60, TIGER: 48, BOW: 50}[item]


def schedules(quotes, repeats, risk, horizon, depth=3):
    best = {}

    def extend(path, army, elapsed, score):
        if len(path) == depth:
            return
        for item in POOL:
            if item not in quotes:
                continue
            done = elapsed + (repeats[item] if item in path else quotes[item])
            if done > horizon:
                continue
            points = score + utility(item, army, risk) * (horizon + 1 - done)
            steps = path + [item]
            if steps[0] not in best or points > best[steps[0]]["score"]:
                best[steps[0]] = dict(steps=steps, score=points, duration=done)
            extend(steps, army if item == CAMPUS else army + [item], done, points)

    extend([], risk["defenders"], 0, 0)
    return best


def decide(frame, area):
    state = situation(frame)
    data = checked(frame)
    (city,) = data["cities"]["cities"]
    quotes = state["quotes"]
    if state["current"] != "nothing" or not quotes or city["production"] <= 0:
        raise ValueError("Need idle queue and positive production quotes")
    risk = assess(data, state, area)
    horizon = max(risk["window"], min(quotes.values()))
    final = data["overview"].get("max_turns")
    if final and final >= state["turn"]:
        horizon = min(horizon, final - state["turn"] + 1)
    repeats = {
        row["item_name"]: max(row["turns"], math.ceil(row["cost"] / city["production"]))
        for row in data[f"production_{state['city']}"]
        if row["item_name"] in quotes
    }
    options = schedules(quotes, repeats, risk, horizon)
    if not options:
        raise ValueError("No feasible sequence")
    values = {item: option["score"] for item, option in options.items()}
    plan = optimize(frame, preferences={"values": values, "horizon": horizon})
    if plan["status"] != "optimal" or len(plan["first_decisions"]) != 1:
        raise ValueError("No certified first step")
    (step,) = plan["first_decisions"]
    verb, category, item = step["choice"].split(":")
    if (
        verb != "produce"
        or step["group"] != f"city:{state['city']}"
        or plan["context"]["horizon"] != horizon
    ):
        raise ValueError("Unexpected production model")
    return dict(
        version="v4",
        policy=fingerprint(),
        input_sha256=digest(frame),
        terrain_sha256=digest(area),
        state=state,
        risk=risk,
        horizon=horizon,
        repeats=repeats,
        options=options,
        values=values,
        choice=item,
        eta=state["turn"] + quotes[item],
        lower=plan["lower"],
        upper=plan["upper"],
        model=plan["model_sha256"],
        command=f"city set-production {state['city']} {category} {item} --execute",
    )
