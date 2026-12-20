"""Endpoint observations only. No inference that a particular action caused a change."""
from .search import integer, require
from .turn import checked, loyalty_window


def changed(a, b, fields):
    return {k: [a[k], b[k]] for k in fields if k in a and k in b and a[k] != b[k]}


def _index(rows, key):
    result = {}
    for row in rows:
        identifier = integer(row[key])
        require(identifier not in result, f"Duplicate {key} in observation")
        result[identifier] = row
    return result


def _influence(a, b, owner):
    player_keys = {str(i) for i in range(63)}

    def states(sample):
        integer(sample["tokens_available"])
        result = _index(sample["city_states"], "player_id")
        for pid, city in result.items():
            require(pid != owner and pid <= 62, "Invalid city-state owner")
            integer(city["effective_envoys"])
            rivals = city.get("known_rival_envoys")
            if rivals is not None:
                require(isinstance(rivals, dict), "Invalid rival counts")
                for key, count in rivals.items():
                    require(key in player_keys and int(key) != owner and int(key) not in result,
                            "Invalid rival owner")
                    integer(count)
        return result

    old, new = states(a), states(b)
    delta = changed(a, b, ("tokens_available", "can_keep_envoys"))
    if old.keys() != new.keys():
        delta["new_city_state_ids"] = sorted(new.keys() - old.keys())
        delta["missing_city_state_ids"] = sorted(old.keys() - new.keys())
    for pid in sorted(old.keys() & new.keys()):
        x, y = old[pid], new[pid]
        entry = changed(x, y, ("effective_envoys", "can_send_envoy", "suzerain_id", "suzerain_name", "is_at_war"))
        # Compare only shared observations. Losing sight of a player is not a drop to zero.
        left, right = x.get("known_rival_envoys") or {}, y.get("known_rival_envoys") or {}
        rivals = changed(left, right, sorted(left.keys() & right.keys(), key=int))
        if rivals:
            entry["known_rival_envoys"] = rivals
        if entry:
            delta.setdefault("city_states", {})[str(pid)] = entry
    return delta


def _diplomacy(a, b, owner):
    def contacts(rows):
        by_id = _index(rows, "player_id")
        require(owner not in by_id, "Diplomatic roster contains the local player")
        for pid, row in by_id.items():
            require(pid <= 62 and type(row["has_met"]) is bool and type(row["is_at_war"]) is bool,
                    "Invalid diplomatic status")
        return {pid: row for pid, row in by_id.items() if row["has_met"]}

    old, new = contacts(a), contacts(b)
    delta = {}
    if old.keys() != new.keys():
        delta["new_contact_ids"] = sorted(new.keys() - old.keys())
        delta["missing_contact_ids"] = sorted(old.keys() - new.keys())
    for pid in sorted(old.keys() & new.keys()):
        x, y = old[pid], new[pid]
        entry = changed(x, y, (
            "diplomatic_state", "is_at_war", "relationship_score", "grievances", "access_level",
            "has_delegation", "has_embassy", "they_have_delegation", "they_have_embassy",
            "alliance_type", "alliance_level", "defensive_pact_with_us"))
        for field in ("defensive_pacts", "available_actions"):
            if isinstance(x.get(field), list) and isinstance(y.get(field), list):
                left, right = sorted(x[field]), sorted(y[field])
                if left != right:
                    entry[field] = [left, right]
        if entry:
            delta.setdefault("players", {})[str(pid)] = entry
    return delta


def _agents(a, b, owner):
    def roster(rows):
        require(all(integer(s["local_player_id"]) == owner and not s.get("game_over") for s in rows),
                "Spy observation outside active player scope")
        # Captives and travelling agents have no durable on-map ID to join on.
        return _index((s for s in rows if "holder" not in s and s["status"] != "in_transit"), "unit_id")

    old, new = roster(a), roster(b)
    delta = {}
    if old.keys() != new.keys():
        delta["new_on_map_ids"] = sorted(new.keys() - old.keys())
        delta["missing_on_map_ids"] = sorted(old.keys() - new.keys())
    for uid in sorted(old.keys() & new.keys()):
        entry = changed(old[uid], new[uid], (
            "rank", "xp", "moves", "needs_promotion", "status", "current_mission", "mission_end_turn",
            "is_escaping", "escape_routes", "x", "y", "city_owner", "city_name"))
        if entry:
            delta.setdefault("on_map", {})[str(uid)] = entry
    return delta


def changes(previous, current):
    before, after = checked(previous), checked(current)
    old, new = previous["identity"], current["identity"]
    elapsed = new["turn"] - old["turn"]
    require(elapsed >= 0 and all(old[k] == new[k] for k in ("civilization", "seed", "player_id")),
            "Observations must be chronological and from the same player and world")

    def cities(frame):
        return {c["city_id"]: c for c in frame["cities"]["cities"]}

    a, b = cities(before), cities(after)
    cities_changed = {}
    for cid in sorted(a.keys() & b.keys()):
        x, y = a[cid], b[cid]
        delta = changed(x, y, ("currently_building", "production_turns_left", "production",
                               "population", "science", "culture", "gold", "housing", "amenities",
                               "loyalty", "loyalty_per_turn", "religion_majority_id"))
        last, now = loyalty_window(x), loyalty_window(y)
        if last != now:
            delta["loyalty_window"] = [last, now]
        if elapsed and last["trend"] == "falling" and now["trend"] != "unknown":
            expected = max(0, x["loyalty"] + elapsed * x["loyalty_per_turn"])
            delta["loyalty_error_vs_frozen_rate"] = y["loyalty"] - expected
        # Only compare ETA for the same reported item. A repeated project may
        # be a new instance, so this is a drift signal, not a completion proof.
        if (x["currently_building"] == y["currently_building"] not in ("nothing", "QUEUE_CURRENT_ITEM_UNKNOWN")
                and all(type(z.get("production_turns_left")) is int and z["production_turns_left"] >= 0
                        for z in (x, y))):
            shift = elapsed + y["production_turns_left"] - x["production_turns_left"]
            if shift:
                delta["projected_finish_shift_turns"] = shift
        if delta:
            cities_changed[str(cid)] = delta

    def players(frame):
        return {p["player_id"]: p for p in frame["victory"]["players"]}

    p, q = players(before), players(after)
    victory = {}
    for pid in sorted(p.keys() & q.keys()):
        delta = changed(p[pid], q[pid], ("score", "diplomatic_vp", "science_vp", "science_rate",
                                         "techs_researched", "civics_completed", "military_strength",
                                         "religion_cities", "tourism", "staycationers",
                                         "religion_civilizations", "culture_visiting", "culture_required"))
        if delta:
            victory[str(pid)] = delta
    optional = {}
    for section, compare in (("envoys", _influence), ("spies", _agents), ("diplomacy", _diplomacy)):
        if section in before and section in after:
            optional[section] = compare(before[section], after[section], old["player_id"])
    return dict(**optional, turns=[old["turn"], new["turn"]], elapsed=elapsed,
                overview=changed(before["overview"], after["overview"], (
                    "gold", "gold_per_turn", "faith", "science_yield", "culture_yield", "diplomatic_favor",
                    "total_population", "current_research", "current_civic", "total_maintenance")),
                cities=cities_changed, new_city_ids=sorted(b.keys()-a.keys()),
                missing_city_ids=sorted(a.keys()-b.keys()), victory=victory,
                blockers=changed(before, after, ("blockers",)).get("blockers", []))
