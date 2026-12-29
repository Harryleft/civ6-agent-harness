import hashlib
import inspect

from civ_mcp.planning import digest, optimize
from civ_mcp.planning.turn import checked


CAMPUS = "PROJECT_ENHANCE_DISTRICT_CAMPUS"
TIGER = "UNIT_CHINESE_CROUCHING_TIGER"
SPEAR = "UNIT_SPEARMAN"
BOW = "UNIT_CROSSBOWMAN"
CHARIOT = "UNIT_HEAVY_CHARIOT"
POOL = (CAMPUS, TIGER, SPEAR, BOW, CHARIOT)


def standard(state):
    if state["war"]:
        return [TIGER, BOW, SPEAR, CHARIOT, CAMPUS]
    return list(POOL)


POLICIES = {"v0": standard}


def situation(frame):
    data = checked(frame)
    city, = data["cities"]["cities"]
    us = frame["identity"]["player_id"]
    players = {p["player_id"]: p["military_strength"] for p in data["victory"]["players"]}
    rivals = [p for p in data["diplomacy"] if p["has_met"] and
              (p["is_at_war"] or p["diplomatic_state"] in {"DENOUNCED", "UNFRIENDLY", "WAR"})]
    quotes = {opt["item_name"]: opt["turns"] for opt in data[f"production_{city['city_id']}"]
              if opt["can_produce"] and opt["item_name"] in POOL and opt["turns"] > 0}
    return dict(city=city["city_id"], turn=frame["identity"]["turn"], current=city["currently_building"],
                remaining=city["production_turns_left"], wall=city["wall_hp"], hp=city["garrison_hp"],
                gold=data["overview"]["gold"], science=data["overview"]["science_yield"],
                war=any(p["is_at_war"] for p in rivals), strength=players[us],
                rival=max((players[p["player_id"]] for p in rivals if p["player_id"] in players), default=None),
                forces=sorted(u["unit_type"] for u in data["units"] if u["combat_strength"] > 0),
                quotes=quotes)


def fingerprint(version):
    fn = POLICIES[version]
    return hashlib.sha256((repr(POOL) + "".join(inspect.getsource(f) for f in
                          dict.fromkeys((situation, decide, standard, fn)))).encode()).hexdigest()


def decide(frame, version):
    state = situation(frame)
    if state["current"] != "nothing":
        raise ValueError("Queue is not idle")
    order = POLICIES[version](state)
    if sorted(order) != sorted(POOL):
        raise ValueError("Expected a permutation of the shared production pool")
    values = {item: len(order) - i for i, item in enumerate(order)}
    plan = optimize(frame, preferences={"values": values, "horizon": 10})
    if plan["status"] != "optimal" or len(plan["first_decisions"]) != 1:
        raise ValueError("No certified single decision")
    step, = plan["first_decisions"]
    verb, category, item = step["choice"].split(":")
    if verb != "produce" or step["group"] != f"city:{state['city']}":
        raise ValueError("Unexpected solver action")
    return dict(version=version, policy=fingerprint(version), input_sha256=digest(frame), state=state,
                values=values, choice=item, eta=state["turn"] + state["quotes"][item],
                lower=plan["lower"], upper=plan["upper"], model=plan["model_sha256"],
                command=f"city set-production {state['city']} {category} {item} --execute")


def mobilize(state):
    if state["rival"] is None or state["rival"] < 3 * max(1, state["strength"]):
        return standard(state)
    if SPEAR not in state["forces"]:
        return [SPEAR, CHARIOT, TIGER, BOW, CAMPUS]
    if TIGER not in state["forces"] or state["war"]:
        return [TIGER, BOW, SPEAR, CHARIOT, CAMPUS]
    return standard(state)


POLICIES["v1"] = mobilize


def ranged(state):
    if state["rival"] is not None and state["rival"] >= 3 * max(1, state["strength"]):
        if state["war"] or state["forces"].count(BOW) < 5:
            return [BOW, TIGER, SPEAR, CHARIOT, CAMPUS]
    return standard(state)


POLICIES["v2"] = ranged


def relief(state):
    if not state["war"] and (state["rival"] is None or state["rival"] < 2.5 * max(1, state["strength"])):
        return standard(state)
    if not state["war"] and len(state["forces"]) >= 7:
        return standard(state)
    if not state["war"] and state["forces"].count(BOW) < 4:
        return [BOW, TIGER, SPEAR, CHARIOT, CAMPUS]
    if not state["war"] and TIGER not in state["forces"]:
        return [TIGER, BOW, SPEAR, CHARIOT, CAMPUS]
    military = [SPEAR, CHARIOT, TIGER, BOW]
    return sorted(military, key=lambda item: state["quotes"].get(item, 100)) + [CAMPUS]


POLICIES["v3"] = relief
