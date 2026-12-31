from civ_mcp.planning import digest, optimize
from civ_mcp.planning.search import integer, label, require
from civ_mcp.planning.turn import checked

from .forecast import forecast
from .path import schedule

VERSIONS = ("S0", "S1", "S2", "S3")
LAUNCH = "PROJECT_LAUNCH_EXOPLANET_EXPEDITION"
PORT = "DISTRICT_SPACEPORT"


def observe(frame):
    d = checked(frame)
    v = d["victory"]
    prod = {c["city_id"]: [dict(name=r["item_name"], turns=r["turns"])
                           for r in d.get(f"production_{c['city_id']}", [])
                           if r["can_produce"] is True and type(r["turns"]) is int and r["turns"] > 0
                           and (r["category"] != "DISTRICT" or r.get("resume_site"))]
            for c in d["cities"]["cities"]}
    wars = sorted(p["civ_name"] for p in d["diplomacy"] if p["has_met"] and p["is_at_war"]) if "diplomacy" in d else None
    us = next(p for p in v["players"] if p["player_id"] == v["local_player_id"])
    require(len({p["name"] for p in v["players"]}) == len(v["players"]), "Ambiguous civilizations")
    return dict(turn=frame["identity"]["turn"], ours=us["name"], cities=d["cities"]["cities"], wars=wars,
                production=prod, victory=v, research=d.get("research", {}))


def next_project(obs):
    return next((p for p in (obs.get("victory") or {}).get("space_projects", [])
                 if p["status"] != "completed"), None)


def milestones(obs, item):
    quotes = []
    for c in obs["cities"]:
        owner = str(c["city_id"])
        if c["currently_building"] == item:
            eta = c["production_turns_left"]
            if type(eta) is int and eta > 0:
                quotes.append((eta, owner, "queued"))
        else:
            for r in obs["production"].get(c["city_id"], []):
                if r["name"] == item and type(r["turns"]) is int and r["turns"] > 0:
                    quotes.append((r["turns"], owner, "quote"))
    known = {c["city_id"] for c in obs["cities"]}
    for city, rows in obs["production"].items():
        if city not in known:
            quotes.extend((r["turns"], str(city), "quote") for r in rows if r["name"] == item
                          and type(r["turns"]) is int and r["turns"] > 0)
    return sorted(quotes)


def plan_path(obs, intent, race):
    deadline = race["deadline"]
    if deadline is not None:
        deadline = max(0, deadline - integer(intent.get("buffer", 0)))
    task = intent.get("item")
    project = next_project(obs)
    if not task and project and intent["route"] == "science":
        task = project["project_type"]
    paths = {}
    for name, tasks in intent.get("alternatives", {}).items():
        paths[label(name)] = schedule(tasks, intent.get("stock", {}), deadline)
    candidates = milestones(obs, task) if task else []
    for eta, owner, source in candidates:
        key = f"{source}:{owner}"
        require(key not in paths, "Ambiguous quote")
        steps = [dict(id=task, owner=owner, duration=eta)]
        paths[key] = schedule(steps, {}, deadline)
        c = next((c for c in obs["cities"] if str(c["city_id"]) == owner), None)
        if not c:
            continue
        wait = c["production_turns_left"]
        if source == "quote" and c["currently_building"] != "nothing" and type(wait) is int and wait > 0:
            keep = dict(id=c["currently_building"], owner=owner, duration=wait)
            paths[f"finish_first:{owner}"] = schedule([keep, dict(steps[0], after=[keep["id"]])], {}, deadline)
    missing = []
    if task and not candidates:
        missing.append(task)
        if project and task == project["project_type"] and project.get("has_tech") is False:
            tech = project["tech_prereq"]
            quote = next((x for x in obs.get("research", {}).get("available_techs", [])
                          if x["tech_type"] == tech and type(x["turns"]) is int and x["turns"] > 0), None)
            if quote:
                paths["unlock"] = schedule([dict(id=tech, duration=quote["turns"], owner="research")], {}, deadline)
            else:
                missing.append(tech)
    best = min((k for k, v in paths.items() if v["duration"] is not None and k != "unlock"),
               key=lambda k: paths[k]["duration"], default=None)
    slack = paths[best]["slack"] if best else None
    return dict(target=task, missing=missing, paths=paths, fastest_witness=best, slack=slack,
                scope="declared milestone only", remaining=deadline)


def assess(version, obs, previous=None, intent=None):
    require(version in VERSIONS, "Unknown strategy version")
    turn = integer(obs["turn"])
    previous = previous or {}
    require(not previous or previous["version"] == version and previous["turn"] <= turn
            and previous["ours"] == obs["ours"], "Stale or mismatched history")
    state = dict(version=version, turn=turn, ours=obs["ours"])
    if version == "S0":
        return state
    old = previous.get("intent")
    goal = intent if intent is not None else old
    require(isinstance(goal, dict), "Set an initial intention")
    for k in ("route", "fallback", "milestone", "reason", "reconsider"):
        label(goal.get(k))
    events = []
    changed = old is None or any(goal.get(k) != old.get(k) for k in ("route", "fallback", "milestone", "item", "due"))
    if changed:
        events.append("commit" if not old else "revise")
    if turn >= previous.get("next_review", turn + 1):
        events.append("review_due")
    wars = obs.get("wars")
    if wars is not None and set(wars) - set(previous.get("wars") or []):
        events.append("war")
    state.update(intent=goal, wars=previous.get("wars") if wars is None else wars)
    if "due" in goal and turn >= integer(goal["due"]):
        events.append("milestone_due")
    if "item" in goal:
        item = label(goal["item"])
        quotes = milestones(obs, item)
        progress = next((p["status"] for p in (obs.get("victory") or {}).get("space_projects", [])
                         if p["project_type"] == item), None)
        state["status"] = ("completed" if progress == "completed" else "executing" if any(
            q[2] == "queued" for q in quotes) else "blocked" if progress in ("locked", "blocked") else "committed")
        if state["status"] != previous.get("status"):
            events.append(state["status"])
        if quotes:
            state["finish"] = turn + quotes[0][0]
            if not changed and state["finish"] > previous.get("finish", state["finish"]):
                events.append("slip")
    if version in ("S2", "S3"):
        v = obs.get("victory") or {}
        active = "enabled_known" not in v or v["enabled_known"] and "VICTORY_TECHNOLOGY" in v["enabled_victories"]
        race, tracks = forecast(turn, v.get("players", []) if active else [], obs["ours"], previous.get("tracks", {}))
        own = next((c for c in race["clocks"] if c["ours"]), None)
        if own and own["eta"] is None and active:
            launches = milestones(obs, LAUNCH)
            if launches:
                t, city, basis = launches[0]
                race["launch_scenario"] = dict(owner=city, basis=basis, launch=t,
                                               arrival_at_one=t + int(own["target"] - own["progress"]),
                                               assumption="one per turn after launch, no laser or interruption")
        state.update(race=race, tracks=tracks)
        if race["deadline"] is not None:
            state["arrival"] = turn + race["deadline"]
            if "arrival" not in previous or previous["race"]["rival"] != race["rival"]:
                events.append("rival")
            elif state["arrival"] < previous["arrival"]:
                events.append("accelerating")
        elif "arrival" in previous:
            events.append("clock_missing")
        if version == "S3":
            state["path"] = plan_path(obs, goal, race)
            slack = state["path"]["slack"]
            if slack is not None and slack <= 0:
                events.append("late" if slack < 0 else "no_margin")
            if state["path"]["missing"] and not previous.get("path", {}).get("missing"):
                events.append("missing_prerequisite")
    level = (3 if "late" in events else 2 if set(events) & {"rival", "war", "no_margin", "accelerating",
             "review_due", "milestone_due", "completed", "revise"} else int(bool(events)))
    return dict(state, events=events, review=level,
                next_review=turn+10 if level >= 2 or changed else previous["next_review"])


def advise(frame, version, preferences, previous=None, intent=None):
    obs = observe(frame)
    state = assess(version, obs, previous, intent)
    result = optimize(frame, preferences=preferences)
    context = result["context"]
    return dict(state=state, input_sha256=digest(frame), advisory=True, submitted=False,
                preferences=preferences, solver={k: result.get(k) for k in
                    ("status", "first_decisions", "model_sha256", "lower", "upper")},
                science=context["science"], clocks=context["clocks"],
                warnings=context["warnings"], missing=context["missing"])
