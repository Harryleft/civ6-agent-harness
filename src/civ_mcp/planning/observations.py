"""Endpoint observations only. No inference that a particular action caused a change."""
from .search import require
from .turn import checked, loyalty_window


def changes(previous, current):
    before, after = checked(previous), checked(current)
    old, new = previous["identity"], current["identity"]
    elapsed = new["turn"] - old["turn"]
    require(elapsed >= 0 and all(old[k] == new[k] for k in ("civilization", "seed", "player_id")),
            "Observations must be chronological and from the same player and world")

    def changed(a, b, fields):
        return {k: [a[k], b[k]] for k in fields if k in a and k in b and a[k] != b[k]}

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
    return dict(turns=[old["turn"], new["turn"]], elapsed=elapsed,
                overview=changed(before["overview"], after["overview"], (
                    "gold", "gold_per_turn", "faith", "science_yield", "culture_yield", "diplomatic_favor",
                    "total_population", "current_research", "current_civic", "total_maintenance")),
                cities=cities_changed, new_city_ids=sorted(b.keys()-a.keys()),
                missing_city_ids=sorted(a.keys()-b.keys()), victory=victory,
                blockers=changed(before, after, ("blockers",)).get("blockers", []))
