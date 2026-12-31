from civ_mcp.planning.search import require
from civ_mcp.planning.turn import checked
from scripts.civ_learn.production import BOW, CAMPUS, POOL, SPEAR, standard
from scripts.civ_learn.tactical import distance

from .forecast import forecast
from .path import schedule
from .strategy import VERSIONS


def _phase(data, city, previous, war):
    rivals = {p["player_id"] for p in data["diplomacy"] if p["has_met"] and
              (p["is_at_war"] or p["diplomatic_state"] in {"WAR", "DENOUNCED", "UNFRIENDLY"})}
    guards = [u for u in data["units"] if u["combat_strength"] > 0 and distance(city, u) <= 2]
    exposed = any(t["owner_id"] in rivals and distance(city, t) <= 3 and
                  max(t["combat_strength"], t["ranged_strength"]) > 0 for t in data["threats"])
    strength = {p["player_id"]: p["military_strength"] for p in data["victory"]["players"]}
    ours = max(1, strength[data["victory"]["local_player_id"]])
    enemy = max((strength.get(p, 0) for p in rivals), default=0)
    ongoing = previous.get("intent", {}).get("phase") == "mobilize"
    if war:
        phase = "war"
    elif len(guards) < 6 and (exposed or enemy >= 2 * ours or (ongoing and enemy > ours)):
        phase = "mobilize"
    else:
        phase = "research"
    ranged = sum(u["ranged_strength"] > 0 for u in guards)
    return phase, SPEAR if 2 * ranged > len(guards) else BOW


def _paths(city, quotes, units, deadline, defend):
    tasks = {k: dict(id=k, owner=str(city["city_id"]), duration=v) for k, v in quotes.items()}
    times = {u: schedule([tasks[u]], {}, deadline)["duration"] for u in units if u in tasks}
    if not times:
        return units, {}
    ranked = sorted(units, key=lambda u: times.get(u, float("inf")))
    guard = ranked[0]
    first, other = (guard, CAMPUS) if defend or CAMPUS not in tasks else (CAMPUS, guard)
    paths = {"immediate": [tasks[first]]}
    if other in tasks:
        paths["defer"] = [tasks[other], dict(tasks[first], after=[other])]
    return ranked, paths


def policy(frame, version, previous):
    require(version in VERSIONS, "Unknown strategy version")
    data = checked(frame)
    city, = data["cities"]["cities"]
    current, remaining = city["currently_building"], city["production_turns_left"]
    idle = current == "nothing"
    war = any(p["has_met"] and p["is_at_war"] for p in data["diplomacy"])
    order = standard({"war": war})
    intent, switch = None, False
    if version != "S0":
        previous = previous or {}
        phase, preferred = _phase(data, city, previous, war)
        quotes = {r["item_name"]: r["turns"] for r in data[f"production_{city['city_id']}"]
                  if r["item_name"] in POOL and r["can_produce"] is True
                  and type(r["turns"]) is int and 0 < r["turns"] <= 10}
        if current in POOL and type(remaining) is int and remaining > 0:
            quotes[current] = remaining
        victory, deadline = data["victory"], None
        if version in ("S2", "S3") and victory["enabled_known"] and "VICTORY_TECHNOLOGY" in victory["enabled_victories"]:
            ours = next(p["name"] for p in victory["players"] if p["player_id"] == victory["local_player_id"])
            race, _ = forecast(frame["identity"]["turn"], victory["players"], ours, previous.get("tracks", {}))
            deadline = race["deadline"]
            if not war and deadline is not None and CAMPUS in quotes and quotes[CAMPUS] < deadline <= 10:
                phase = "race"
        defend = phase in ("war", "mobilize")
        units = [preferred] + [u for u in POOL if u not in (preferred, CAMPUS)]
        intent = dict(phase=phase, route="defense" if defend else "science",
                      fallback="science" if defend else "defense",
                      milestone="补充一支守军" if defend else "完成一次学院项目",
                      reason={"war": "已交战，持续增援", "mobilize": "近卫不足六支且有敌情或军力劣势",
                              "research": "当前未触发增援条件", "race": "对手航程逼近且学院可在预计达标前完工"}[phase],
                      reconsider="外交、可见威胁、城周兵力、工期或航程变化时重评")
        if version == "S3":
            units, paths = _paths(city, quotes, units, deadline, defend)
            intent["alternatives"] = paths
            if (war and current == CAMPUS and type(city.get("queue_size")) is int and city["queue_size"] == 1
                    and "defer" in paths and type(remaining) is int and remaining > 1):
                now, wait = (schedule(paths[k], {}, deadline)["duration"] for k in ("immediate", "defer"))
                switch = now < remaining and now < wait
        order = units + [CAMPUS] if defend else [CAMPUS] + units
        target = next((item for item in order if item in quotes), None)
        if target:
            intent["item"] = target
    if not idle:
        if switch:
            return intent, dict(horizon=10, replan=True, values={target: 2, current: 1})
        if current == "QUEUE_CURRENT_ITEM_UNKNOWN" or type(remaining) is not int or remaining <= 0:
            return intent, dict(horizon=10, values={})
        return intent, dict(horizon=max(10, remaining), replan=True, values={current: 1})
    return intent, dict(horizon=10, values={item: len(order) - i for i, item in enumerate(order)})
