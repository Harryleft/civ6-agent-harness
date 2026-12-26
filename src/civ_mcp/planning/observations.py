"""Endpoint observations only. No inference that a particular action caused a change."""
from operator import itemgetter

from civ_mcp.lua.installments import installments
from .search import integer, label, require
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


def _overview(a, b):
    delta = changed(a, b, (
        "gold", "gold_per_turn", "gold_income", "total_maintenance", "unit_maintenance",
        "faith", "science_yield", "culture_yield", "diplomatic_favor", "favor_per_turn",
        "total_population", "current_research", "current_civic", "score", "era_score",
        "current_age", "era_dark_threshold", "era_golden_threshold"))
    # New obligations can precede the treasury rate change. Preserve identical
    # parallel contracts and never treat an unobserved deal list as empty.
    terms = [installments(row.get("gold_installments"), row["turn"], me=row["player_id"]) for row in (a, b)]
    if None not in terms:
        key = itemgetter("partner_id", "direction", "enacted_turn", "duration", "amount")
        old, new = (sorted(rows, key=key) for rows in terms)
        if old != new:
            delta["gold_installments"] = [old, new]
    return delta


def _units(before, after):
    def roster(frame):
        rows = _index(frame["units"], "unit_id")
        require(len(rows) == integer(frame["overview"]["num_units"]) == len({uid % 65536 for uid in rows})
                and all(integer(row["unit_index"]) == uid % 65536 for uid, row in rows.items()),
                "Inconsistent unit roster")
        return rows

    old, new = roster(before), roster(after)
    delta = {}
    # A reused slot, even on the same tile, cannot prove an upgrade or a death.
    for key, seen, other in (("added", new, old), ("removed", old, new)):
        if ids := sorted(seen.keys() - other.keys()):
            delta[key] = {str(uid): label(seen[uid]["unit_type"]) for uid in ids}
    for uid in sorted(old.keys() & new.keys()):
        a, b = old[uid], new[uid]
        entry = changed(a, b, (
            "unit_type", "x", "y", "health", "max_health", "combat_strength", "ranged_strength", "siege",
            "base_anti_air_strength", "anti_air_strength", "air_cover_listed", "has_see_hidden", "naval_raider_passives",
            "moves_remaining", "max_moves", "ready_to_move", "needs_promotion", "build_charges",
            "activity", "fortify_turns", "attacks_remaining", "ranged_attack", "movement_passives", "base_resource_upkeep",
            "air_slots", "carried_aircraft", "air_base", "air_status",
            "support_abilities", "support_base_sight", "support_candidates",
            "action_charges", "religion", "can_upgrade", "upgrade_target", "upgrade_cost", "upgrade_resource", "upgrade_reasons"))
        for key in ("targets", "valid_improvements"):
            if isinstance(a.get(key), list) and isinstance(b.get(key), list):
                if diff := _membership(set(a[key]), set(b[key])):
                    entry[key] = diff
        if entry:
            delta.setdefault("changed", {})[str(uid)] = entry
    return delta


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


def _membership(old, new):
    if old == new:
        return {}
    return {"added": sorted(new - old), "removed": sorted(old - new)}


def _orders(rows):
    result = {}
    for row in rows:
        name, kind = label(row["item_name"]), row["category"]
        require(kind in ("UNIT", "BUILDING", "DISTRICT", "PROJECT") and name.startswith(kind + "_")
                and ":" not in name and type(row["is_repair"]) is bool, "Invalid order identity")
        if row["is_repair"]:
            require(kind in ("BUILDING", "DISTRICT"), "Invalid repair")
            name += ":repair"
            if kind == "DISTRICT":
                name += f"@{integer(row['repair_x'])},{integer(row['repair_y'])}"
        require(name not in result, "Duplicate production order")
        quotes = {}
        for quote in row["purchases"]:
            currency = quote["currency"]
            require(currency in ("YIELD_GOLD", "YIELD_FAITH") and currency not in quotes, "Invalid quote currency")
            quotes[currency] = quote
        result[name] = row, quotes
    return result


def _order_changes(a, b):
    old, new = _orders(a), _orders(b)
    delta = _membership(old.keys(), new.keys())
    for name in sorted(old.keys() & new.keys()):
        (x, left), (y, right) = old[name], new[name]
        entry = changed(x, y, ("cost", "production_progress", "turns", "can_produce",
                               "production_reasons", "building_placement", "resume_site", "strategic_cost", "resource_upkeep",
                               "population_rule", "max_player_instances"))
        # Balances are player-wide and already reported in the overview.
        for currency in sorted(left.keys() | right.keys()):
            if currency in left and currency in right:
                change = changed(left[currency], right[currency], ("cost", "visible", "can_purchase", "reasons"))
            else:
                change = {"observed": [currency in left, currency in right]}
            if change:
                entry.setdefault("purchases", {})[currency] = change
        if entry:
            delta.setdefault("changed", {})[name] = entry
    return delta


def _trade(a, b):
    def roster(sample):
        traders = _index(sample["traders"], "unit_id")
        active = integer(sample["active_count"])
        integer(sample["capacity"])
        require(len({uid % 65536 for uid in traders}) == len(traders)
                and all(type(t["on_route"]) is bool for t in traders.values())
                and active == sum(t["on_route"] for t in traders.values())
                and (sample["occupied_slots"] is None or integer(sample["occupied_slots"]) >= active),
                "Inconsistent trade observation")
        return traders
    old, new = roster(a), roster(b)
    delta = changed(a, b, ("capacity", "occupied_slots", "active_count", "ghost_count"))
    if membership := _membership(old.keys(), new.keys()):
        delta["trader_ids"] = membership
    for uid in sorted(old.keys() & new.keys()):
        entry = changed(old[uid], new[uid], ("on_route", "route_origin", "route_dest", "route_owner",
                                            "origin_yields", "dest_yields", "has_moves", "x", "y"))
        if entry:
            delta.setdefault("traders", {})[str(uid)] = entry
    return delta


def _congress(a, b):
    delta = changed(a, b, ("is_in_session", "turns_until_next", "native_stage", "local_request", "favor",
                            "max_votes", "favor_costs", "vote_cost_status", "proposal_status", "vote_allocation"))
    def rules(frame):
        return {(label(r["resolution_type"]), r["chosen_label"], r["chosen_thing"])
                for r in frame["resolutions"] if r["is_passed"] is True}
    if rules(a) != rules(b):
        delta["passed_resolutions"] = [sorted(map(list, rules(frame)), key=str) for frame in (a, b)]
    return delta


def changes(previous, current):
    before, after = checked(previous), checked(current)
    old, new = previous["identity"], current["identity"]
    elapsed = new["turn"] - old["turn"]
    require(elapsed >= 0 and all(old[k] == new[k] for k in ("civilization", "seed", "player_id")),
            "Observations must be chronological and from the same player and world")

    def cities(frame):
        rows = _index(frame["cities"]["cities"], "city_id")
        require({k for k in frame if k.startswith("production_")} <= {f"production_{i}" for i in rows},
                "Foreign production section")
        return rows

    a, b = cities(before), cities(after)
    cities_changed = {}
    for cid in sorted(a.keys() & b.keys()):
        x, y = a[cid], b[cid]
        delta = changed(x, y, ("currently_building", "queue_size", "production_turns_left", "production",
                               "population", "science", "culture", "gold", "housing", "amenities",
                               "loyalty", "loyalty_per_turn", "religion_majority_id", "food", "food_surplus",
                               "food_stored", "growth_threshold", "turns_to_grow", "turns_to_starvation",
                               "growth_multiplier", "power", "faith", "defense_strength", "garrison_unit",
                               "garrison_hp", "garrison_max_hp", "wall_hp", "wall_max_hp", "attack_targets_known"))
        for field in ("districts", "completed_districts", "buildings", "damaged_district_sites",
                      "pillaged_buildings", "pillaged_improvements", "occupied_repairs", "attack_targets"):
            if field == "attack_targets" and not all(c.get("attack_targets_known") is True for c in (x, y)):
                continue
            if isinstance(x.get(field), list) and isinstance(y.get(field), list):
                if diff := _membership(set(x[field]), set(y[field])):
                    delta[field] = diff
        key = f"production_{cid}"
        if key in before and key in after:
            if orders := _order_changes(before[key], after[key]):
                delta["orders"] = orders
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
        return _index(frame["victory"]["players"], "player_id")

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
    for section, compare in (("trade", _trade), ("congress", _congress)):
        if section in before and section in after:
            optional[section] = compare(before[section], after[section])
    for section, compare in (("envoys", _influence), ("spies", _agents), ("diplomacy", _diplomacy)):
        if section in before and section in after:
            optional[section] = compare(before[section], after[section], old["player_id"])
    if "research" in before and "research" in after:
        optional["research"] = changed(before["research"], after["research"], (
            "current_research_turns", "current_civic_turns", "current_civic_progress_pct",
            "current_civic_turns_source", "completed_tech_count", "completed_civic_count"))
    return dict(**optional, turns=[old["turn"], new["turn"]], elapsed=elapsed,
                overview=_overview(before["overview"], after["overview"]), units=_units(before, after),
                cities=cities_changed, new_city_ids=sorted(b.keys()-a.keys()),
                missing_city_ids=sorted(a.keys()-b.keys()), victory=victory,
                blockers=changed(before, after, ("blockers",)).get("blockers", []))
