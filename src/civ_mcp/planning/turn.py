"""Translate a single verified decision frame into bounded, advisory options."""
from __future__ import annotations

import math
import re
from fractions import Fraction

from civ_mcp.devtools.decision_display import ready_frame
from .models import positive_amount
from .search import fields, integer, label, named, require


def checked(frame):
    require(ready_frame(frame) and type(frame["schema_version"]) is int
            and all(flag is True for flag in frame["checks"].values())
            and "presentation" not in frame and not frame.get("error"),
            "Need a fresh, complete structured decision with no pending request")
    data = {k: row["data"] for k, row in frame["sections"].items()}
    require(data["outcome"] is None, "Game already finished")
    identity = frame["identity"]
    player, turn = identity["player_id"], identity["turn"]
    overview, victory = data["overview"], data["victory"]
    require(isinstance(overview, dict) and isinstance(victory, dict)
            and integer(overview["turn"]) == positive_amount(victory["turn"]) == turn
            and integer(overview["player_id"]) == positive_amount(victory["local_player_id"]) == player
            and overview["civilization_type"] == "CIVILIZATION_" + identity["civilization"].upper()
            and victory["complete"] is True, "Frame identity mismatch")
    cities = data["cities"]["cities"]
    require(isinstance(cities, list) and len(cities) == integer(overview["num_cities"])
            and len({integer(c["city_id"]) for c in cities}) == len(cities)
            and all(integer(c["owner_id"]) == player and c["game_identity"] ==
                    [identity["civilization"], identity["seed"]] for c in cities), "City scope mismatch")
    require(isinstance(data["units"], list) and isinstance(data["blockers"], list)
            and all(not item.get("game_over") for item in [*cities, *data["units"]]),
            "Not an active structured frame")
    require(not any(isinstance(section, dict) and section.get("game_over") for section in data.values()),
            "Terminal section in active frame")
    return data


def loyalty_window(city):
    """A frozen-rate scenario. Positive native countdowns can mean recovery."""
    value, rate = city.get("loyalty"), city.get("loyalty_per_turn")
    if not all(type(x) in (float, int) and math.isfinite(x) for x in (value, rate)) or value < 0:
        return {"trend": "unknown", "turns_to_zero_at_current_rate": None}
    return dict(trend="falling" if rate < 0 else "rising" if rate > 0 else "flat",
                turns_to_zero_at_current_rate=math.ceil(Fraction(value) / -Fraction(rate)) if rate < 0 else None)


def recheck(data, intended):
    # A founder, a city's current majority and a unit's religion can all differ.
    if intended is not None:
        require(label(intended).startswith("RELIGION_") and intended != "RELIGION_",
                "Use a native RELIGION_ identifier")
    units = []
    for unit in data["units"]:
        if unit.get("unit_type") not in ("UNIT_MISSIONARY", "UNIT_APOSTLE", "UNIT_MONK"):
            continue
        actual = unit.get("religion")
        status = "unknown" if not intended or not actual else "match" if intended == actual else "mismatch"
        units.append(dict(unit_id=unit["unit_id"], actual=actual, intended=intended, alignment=status))
    return dict(loyalty={str(c["city_id"]): loyalty_window(c) for c in data["cities"]["cities"]},
                spread_units=units, scope="snapshot only; no flip, spread legality or conversion guarantee")


def clocks(victory):
    """Current rates only; a rival estimate is never a hard bound on our deadline."""
    rows = []
    seen = set()
    for player in victory["players"]:
        pid = integer(player["player_id"])
        require(pid not in seen, "Duplicate victory player")
        seen.add(pid)
        row = {"player": pid, "name": player["name"]}
        enabled = victory["enabled_victories"] if victory["enabled_known"] else []
        if "VICTORY_TECHNOLOGY" in enabled:
            needed, current, speed = [positive_amount(player[k]) for k in
                                      ("science_vp_needed", "science_vp", "science_rate")]
            if needed > 0:
                row["science_turns_at_current_rate"] = (0 if current >= needed else
                                                        math.ceil((needed-current)/speed) if speed else None)
        if "VICTORY_DIPLOMATIC" in enabled and victory.get("diplomatic_vp_needed"):
            row["diplomatic_points_left"] = max(0, victory["diplomatic_vp_needed"]-player["diplomatic_vp"])
        for route, prefix, current, threshold in (
            ("VICTORY_CULTURE", "culture", "culture_visiting", "culture_required"),
            ("VICTORY_RELIGIOUS", "religion", "religion_civilizations", "religion_civilizations_required"),
        ):
            have, need = player.get(current), player.get(threshold)
            # GameCore may serialize whole counts as 3.0. Missing data is not zero.
            if (route in enabled and all(type(x) in (int, float) and math.isfinite(x)
                                         and x == int(x) for x in (have, need)) and need > 0 and have >= 0):
                row[prefix + "_gap"] = max(0, int(need - have))
        rows.append(row)
    require(victory["local_player_id"] in seen, "Missing player in victory report")
    return rows


def science_window(data, deadline, cap):
    victory = data["victory"]
    if not victory["enabled_known"] or "VICTORY_TECHNOLOGY" not in victory["enabled_victories"]:
        return None
    player = next(p for p in victory["players"] if p["player_id"] == victory["local_player_id"])
    current, needed, rate = [positive_amount(player[k]) for k in
                             ("science_vp", "science_vp_needed", "science_rate")]
    if not 0 < current < needed or not rate:
        return None
    projects = {"PROJECT_ORBITAL_LASER", "PROJECT_TERRESTRIAL_LASER"}
    groups, missing, stocks, unpriced = [], [], set(), set()
    for city in data["cities"]["cities"]:
        cid = city["city_id"]
        key = f"production_{cid}"
        candidates = []
        if key not in data:
            missing.append(cid)
        current_project = city["currently_building"]
        if current_project in projects and integer(city["production_turns_left"]) > 0:
            candidates.append((city["production_turns_left"], cid, current_project, 0))
        for row in data.get(key, []):
            material = row.get("strategic_cost") or {}
            aluminum = material.get("resource") == "RESOURCE_ALUMINUM"
            if aluminum and material.get("available") is not None:
                stocks.add(integer(material["available"]))
            name = row["item_name"]
            if (name not in projects or name == current_project or row["can_produce"] is not True
                    or type(row["turns"]) is not int or row["turns"] <= 0):
                continue
            cost = 0
            if name == "PROJECT_ORBITAL_LASER" and not positive_amount(row.get("production_progress") or 0):
                if aluminum and material.get("amount") is not None:
                    cost = integer(material["amount"])
                else:
                    unpriced.add(cid)
            candidates.append((row["turns"], cid, name, cost))
        if candidates:
            groups.append(candidates)
    require(len(stocks) <= 1, "Conflicting strategic stockpiles")
    stock = next(iter(stocks), None)
    schedules = {(0, 0): (0, ())}
    for candidates in groups:
        previous = schedules.copy()
        for eta, cid, name, cost in candidates:
            if cost and stock is None:
                unpriced.add(cid)
            for (count, spent), (eta_sum, path) in previous.items():
                if count >= cap or (stock is not None and spent + cost > stock):
                    continue
                key = count + 1, spent + cost
                plan = eta_sum + eta, path + ((eta, cid, name),)
                if key not in schedules or plan < schedules[key]:
                    schedules[key] = plan
    arrivals = [(math.ceil((needed - current + eta_sum) / (rate + count)), count, spent, path)
                for (count, spent), (eta_sum, path) in schedules.items()]
    earliest, count, spent, stations = min(arrivals)
    minimum = min((n for t, n, _, _ in arrivals if t <= deadline), default=None)
    caution = "Terrestrial lasers assume sufficient power. Check native outcome. Missing cities and other speedups excluded."
    if unpriced:
        caution += " This optimistic estimate assumes enough aluminum when stock or starting cost is unknown."
    return dict(scope="one persistent +1 per selected city at listed ETA, constant speed, shared quoted aluminum",
                lower=earliest, upper=earliest, gap=0, metric="earliest crossing in elapsed turns",
                coast=math.ceil((needed-current)/rate), station_cap=cap, min_stations_for_earliest=count,
                min_stations_for_horizon=minimum, missing_city_ids=missing, aluminum_available=stock,
                quoted_aluminum_spend=spent, unpriced_aluminum_city_ids=sorted(unpriced),
                for_earliest=[dict(eta=t, city_id=cid, project=item) for t, cid, item in sorted(stations)],
                caution=caution)


def new_trader_slots(trade, cities):
    # Idle traders already consume unit capacity. A queued trader in an
    # unselected city also reserves a slot (GC34–45). Do not speculate that
    # replanning a queue will free its reservation before another order.
    roster = trade["traders"]
    require(isinstance(roster, list) and all(type(t["on_route"]) is bool for t in roster)
            and len({integer(t["unit_id"]) for t in roster}) == len(roster), "Invalid trader roster")
    active = integer(trade["active_count"])
    occupied = integer(trade["occupied_slots"])
    require(sum(t["on_route"] for t in roster) == active <= occupied, "Inconsistent trader counts")
    reserved = sum(c["currently_building"] == "UNIT_TRADER" for c in cities)
    return max(0, integer(trade["capacity"]) - occupied - (len(roster) - active) - reserved)


def spy_capacity(overview, roster, cities, units):
    # EspionageOverview counts travelling agents and our captives abroad.
    # A foreign agent held here consumes the other player's slot.
    player = overview["player_id"]
    require(isinstance(roster, list) and all(integer(s["local_player_id"]) == player
            and not s.get("game_over") for s in roster), "Invalid spy roster")
    active = [integer(s["unit_id"]) for s in roster if s.get("unit_id") is not None]
    require(sorted(active) == sorted(u["unit_id"] for u in units if u["unit_type"] == "UNIT_SPY"),
            "Inconsistent on-map spies")
    owned = 0
    for spy in roster:
        if "owner" in spy:
            owner, holder = integer(spy["owner"]), integer(spy["holder"])
            require(owner != holder and player in (owner, holder), "Invalid captive owner")
            owned += owner == player
        else:
            require(spy["unit_id"] is not None or spy["status"] == "in_transit", "Invalid travelling spy")
            owned += 1
    reserved = [c["city_id"] for c in cities if c["currently_building"] == "UNIT_SPY"]
    limit = overview.get("spy_capacity")
    return dict(owned=owned, training_city_ids=reserved, limit=limit,
                available=None if limit is None else max(0, integer(limit) - owned - len(reserved)))


def new_spy_slots(overview, roster, cities, units):
    return integer(spy_capacity(overview, roster, cities, units)["available"])


def turn_model(frame, config, *, focus=None):
    data = checked(frame)
    overview, victory = data["overview"], data["victory"]
    fields(config, (), ("values", "caps", "horizon", "reserve", "purchases", "replan", "station_cap", "worlds", "metric", "target", "intended_religion"))
    values = config.get("values")
    caps = config.get("caps", {})
    reserve = config.get("reserve", {})
    require(isinstance(caps, dict) and (values is None or isinstance(values, dict)), "Invalid preferences")
    fields(reserve, (), ("gold", "faith"))
    worlds = config.get("worlds", [dict(name="snapshot")])
    for world in named(worlds):
        fields(world, ("name",), ("weight",))
        integer(world.get("weight", 1), 1)
    metric = config.get("metric", "expected")
    require(metric in ("expected", "worst", "coverage") and ("target" in config) == (metric == "coverage"),
            "Coverage requires a target; other objectives do not accept one")
    integer(config.get("target", 1), 1)
    for k, v in (values or {}).items():
        label(k)
        if isinstance(v, list):
            require(len(v) == len(worlds), "Value count must match worlds")
            for entry in v:
                integer(entry)
        else:
            integer(v)
    horizon = integer(config.get("horizon", 10), 1)
    final = overview.get("max_turns")
    require(not (type(final) is int and 0 < final < overview["turn"]), "Turn limit passed")
    if type(final) is int and final >= overview["turn"] and final > 0:
        horizon = min(horizon, final-overview["turn"]+1)
    buy, replan = config.get("purchases", False), config.get("replan", False)
    require(type(buy) is bool and type(replan) is bool and (values or not (buy or replan)),
            "Purchases and proactive changes require explicit values")
    limits = {"limit:" + label(k): integer(v) for k, v in caps.items()}
    for key in ("gold", "faith"):
        limits[key] = positive_amount(overview[key]) - positive_amount(reserve.get(key, 0))
        require(limits[key] >= 0, "Reserve exceeds balance")
    cities = {c["city_id"]: c for c in data["cities"]["cities"]}
    queued = {label(c["currently_building"]) for c in cities.values()}
    unknown_queue = "QUEUE_CURRENT_ITEM_UNKNOWN" in queued
    milestones = {p["project_type"]: p for p in victory.get("space_projects", [])}
    unique_projects = set(milestones)
    for k in data:
        if k.startswith("production_"):
            require(k in {f"production_{i}" for i in cities}, "Foreign production section")
            for row in data[k]:
                limit = row.get("max_player_instances")
                if row["category"] == "PROJECT" and limit is not None and integer(limit, 1) == 1:
                    unique_projects.add(label(row["item_name"]))
    groups, warnings, missing = [], [], []
    candidates, sites, quotes = {}, {}, {}
    wonder_sites, placed_wonders = {}, {}
    omissions = []
    price_models = {}
    if buy:
        # A purchase can reprice every city before the next order. Discounts
        # and rounding make the next price unknowable from the first quote.
        for cid in cities:
            for row in data.get(f"production_{cid}", []):
                name = row["item_name"]
                if row["category"] == "UNIT" and name in values:
                    model = row.get("purchase_cost_model")
                    require(price_models.setdefault(name, model) == model,
                            "Conflicting unit cost progression across cities")


    def omit(action, reason):
        omissions.append(dict(group=groups[-1]["name"], action=action, reason=reason))

    def group(name):
        options = [dict(name="hold", gain=0)]
        groups.append(dict(name=name, options=options))
        return options

    def add(options, item, action, turns, spend=None, *, material=None, invested=False):
        if values is not None and item not in values:
            return omit(action, "unvalued")
        if type(turns) is not int or turns < 0:
            missing.append(action)
            return omit(action, "missing_eta")
        if turns > horizon:
            return omit(action, "outside_horizon")
        gain = values[item] if values is not None else horizon+1-turns
        costs = dict(spend or {})
        if material is not None:
            fields(material, ("resource", "amount", "available"))
            resource = label(material["resource"])
            require(re.fullmatch(r"RESOURCE_[A-Z0-9_]+", resource), "Invalid strategic resource")
            amount, stock = material["amount"], material["available"]
            if stock is not None:
                require(limits.setdefault(resource, integer(stock)) == stock, "Conflicting strategic stockpiles")
            # IS419–445: an invested ship can resume at zero coal. Purchases and
            # upgrades always use a new quote. Never assume a queue will refund stock.
            if not invested:
                if amount is None or stock is None:
                    if resource not in missing:
                        missing.append(resource)
                    return omit(action, "missing_resource_cost_or_stock")
                costs[resource] = integer(amount)

        if item in unique_projects:
            project = milestones.get(item, {})
            if project.get("status") == "completed" or (project.get("completed_count") or 0) > 0:
                return omit(action, "project_completed")
            if not action.startswith("keep:"):
                if item in queued or project.get("status") == "building":
                    return omit(action, "project_already_queued")
                if unknown_queue:
                    if "production_queues" not in missing:
                        missing.append("production_queues")
                    return omit(action, "unknown_project_queue")
            budget = "limit:" + item
            limits[budget] = min(limits.get(budget, 1), 1)
        if item in ("UNIT_TRADER", "UNIT_SPY") and not action.startswith("keep:"):
            roster, budget = ("trade", "new_traders") if item == "UNIT_TRADER" else ("spies", "new_spies")
            needed = []
            if unknown_queue:
                needed.append("production_queues")
            if roster not in data:
                needed.append(roster)
            if item == "UNIT_SPY" and overview.get("spy_capacity") is None:
                needed.append("spy_capacity")
            if needed:
                missing.extend(key for key in needed if key not in missing)
                return omit(action, "missing_trade_capacity" if item == "UNIT_TRADER" else "missing_spy_capacity")
            if budget not in limits:
                limits[budget] = (new_trader_slots(data["trade"], cities.values()) if item == "UNIT_TRADER"
                                  else new_spy_slots(overview, data["spies"], cities.values(), data["units"]))
            costs[budget] = 1
        if action.startswith("buy:") and item in price_models and price_models[item] not in (
            "NO_COST_PROGRESSION", "COST_PROGRESSION_GAME_PROGRESS"
        ):
            budget = "quote:" + item
            if budget not in limits:
                limits[budget] = 1
                warnings.append(f"{item}: plan one purchase at the current price, then recheck all cities before buying another")
            costs[budget] = 1
        if "limit:"+item in limits:
            costs["limit:"+item] = 1
        if (any(gain) if isinstance(gain, list) else gain > 0):
            options.append(dict(name=action, gain=gain, cost=costs))
            # add() always populates the group just opened by group(). Keep
            # quote units separate from the integer-scaled search budgets.
            if focus == groups[-1]["name"]:
                quotes[action] = dict(quoted_turns=turns,
                                      spend_now={k: float(v) for k, v in costs.items() if k in ("gold", "faith") or k.startswith("RESOURCE_")})
        else:
            omit(action, "zero_value")

    for city_id, city in cities.items():
        key = f"production_{city_id}"
        current = city["currently_building"]
        if current == "QUEUE_CURRENT_ITEM_UNKNOWN":
            warnings.append(f"Unknown queue in city {city_id}; check city list")
            continue
        if current != "nothing" and not (replan or buy):
            continue
        if key not in data:
            missing.append(key)
            continue
        options = group(f"city:{city_id}")
        if current != "nothing" and replan:
            # A reserved order can become invalid after purchasing the last
            # trader. It still occupies the queue but earns no completion value.
            if current == "UNIT_TRADER" and (city["production_turns_left"] < 0 or not any(
                row["item_name"] == current and row["can_produce"] is True for row in data[key]
            )):
                warnings.append(f"City {city_id}: recheck UNIT_TRADER capacity before continuing this queue")
                omit("keep:"+current, "trader_queue_unconfirmed")
            else:
                add(options, current, "keep:"+current, city["production_turns_left"])
        for item in data[key]:
            name = label(item["item_name"])
            require(not item.get("game_over"), "Terminal production row")
            site = item.get("resume_site")
            if site is not None:
                require(isinstance(site, str) and re.fullmatch(r"(?:0|[1-9][0-9]*),(?:0|[1-9][0-9]*)", site)
                        and item["category"] == "DISTRICT" and item["is_repair"] is False
                        and item["can_produce"] is True and name != current
                        and city.get("completed_districts") is not None
                        and f"{name}@{site}" not in city["completed_districts"]
                        and f"{name}@{site}" in city["districts"]
                        and sum(d.endswith("@"+site) for c in cities.values() for d in c["districts"]) == 1,
                        "Inconsistent district resume site")
                if current == "nothing" or replan:
                    add(options, name, f"produce:DISTRICT:{name}:resume@{site}", item["turns"])
                continue
            # Only an existing wonder site can be resumed by name. The
            # placement advisor still has to check tiles for a new site.
            if item["category"] == "BUILDING" and not item["is_repair"]:
                placement = item.get("building_placement")
                if placement == "placed":
                    require(name not in placed_wonders, "Multiple cities claim the same wonder site")
                    placed_wonders[name] = city_id
                elif placement != "ordinary":
                    if name != current and item["can_produce"] is True and (values is None or name in values):
                        if placement == "unplaced":
                            wonder_sites.setdefault(str(city_id), []).append(name)
                            omit(name, "verify_placement")
                        else:
                            if "building_placement" not in missing:
                                missing.append("building_placement")
                            omit(name, "unknown_building_placement")
                    continue
            # An unplaced district may have a one-turn placeholder quote.
            # CanProduce alone does not establish a usable plot or duration.
            if item["category"] == "DISTRICT" and not (
                item["is_repair"] is True and type(item["repair_x"]) is int
                and type(item["repair_y"]) is int and min(item["repair_x"], item["repair_y"]) >= 0
            ):
                if item["can_produce"] is True and name != current:
                    omit(name, "verify_placement")
                if name != current and item["can_produce"] is True and (values is None or name in values):
                    sites.setdefault(str(city_id), []).append(name)
                continue
            suffix = ""
            if item["is_repair"]:
                suffix = ":repair"
                if item["repair_x"] is not None:
                    suffix += f"@{item['repair_x']},{item['repair_y']}"
            action = label(item["category"])+":"+name+suffix
            if (current == "nothing" or replan) and name != current and item["can_produce"] is True:
                progress = item.get("production_progress")
                add(options, name, "produce:"+action, item["turns"], material=item.get("strategic_cost"),
                    invested=progress is not None and positive_amount(progress) > 0)
            if buy:
                for quote in item["purchases"]:
                    if quote["can_purchase"] is not True:
                        continue
                    currency = {"YIELD_GOLD": "gold", "YIELD_FAITH": "faith"}[quote["currency"]]
                    require(quote.get("visible") is True and not quote["reasons"]
                            and positive_amount(quote["balance"]) == positive_amount(overview[currency]),
                            "Inconsistent purchase quote")
                    add(options, name, f"buy:{currency}:{action}", 0,
                        {currency: positive_amount(quote["cost"])}, material=item.get("strategic_cost"))
        if (city.get("queue_size") or 0) > 1 and any(o["name"].startswith("produce:") for o in options):
            warnings.append(f"City {city_id} has {city['queue_size']} orders. Before changing production, read "
                            f"city queue {city_id} and check later orders. To replace only the first, use "
                            f"city queue-replace {city_id} 1 <item> [--x X --y Y] --expect <revision>.")
    if buy:
        for unit in data["units"]:
            if unit["can_upgrade"] is True and unit["upgrade_target"] in values:
                target = label(unit["upgrade_target"])
                add(group(f"unit:{integer(unit['unit_id'])}"), target, "upgrade:"+target,
                    0, {"gold": positive_amount(unit["upgrade_cost"])}, material=unit.get("upgrade_resource"))
    blockers = [row[0] for row in data["blockers"]]
    for kind, key, field in (("RESEARCH", "tech", "current_research"), ("CIVIC", "civic", "current_civic")):
        if f"ENDTURN_BLOCKING_{kind}" not in blockers and not replan:
            continue
        if "research" not in data:
            missing.append("research:"+key)
            continue
        options = group(key)
        status = data["research"]
        current = status[field]
        for item in status["available_"+key+"s"]:
            item_id = label(item[key+"_type"])
            add(options, item_id, ("keep:" if item["name"] == current else "choose:")+item_id, item["turns"])
    # Production and native purchase prices may be fractional. Never round a
    # shared balance up; scale each resource separately to exact integral units.
    scale = {}
    for resource, cap in limits.items():
        costs = [o["cost"] for g in groups for o in g["options"] if resource in o.get("cost", {})]
        scale[resource] = math.lcm(Fraction(cap).denominator, *(c[resource].denominator for c in costs))
        limits[resource] = int(cap*scale[resource])
        for c in costs:
            c[resource] = int(c[resource]*scale[resource])
    def order(option):
        gains = option["gain"]
        # Ordering affects the best available fallback, never the proof.
        return (-(sum(gains) if isinstance(gains, list) else gains*len(worlds)), bool(option.get("cost")))

    for g in groups:
        g["options"].sort(key=order)
        candidates[g["name"]] = len(g["options"])
    context = dict(scope="selected city, upgrade and research options only; one decision per group",
                   objective="specified points by horizon" if values is not None else "early completion proxy for idle choices",
                   horizon=horizon, units_per_resource=scale, clocks=clocks(victory), blockers=blockers,
                   warnings=warnings, missing=missing, candidates=candidates, district_sites_to_verify=sites,
                   wonder_sites_to_verify=wonder_sites,
                   ready_units=[u["unit_id"] for u in data["units"] if u["ready_to_move"] is True],
                   constraints="Current quotes and shared stocks only. Future upkeep excluded. Recheck legality after each change.")
    if focus is not None:
        context["quotes"] = quotes
    context["omissions"] = omissions
    context["native_optimality"] = "unknown"
    for row in context["clocks"]:
        if row["player"] != victory["local_player_id"] and row.get("religion_gap") in (0, 1):
            warnings.append(f"Recheck religious victory for player {row['player']}: "
                            f"civilizations remaining {row['religion_gap']}; no safe turn bound")
    context["recheck"] = recheck(data, config.get("intended_religion"))
    for unit in context["recheck"]["spread_units"]:
        if unit["alignment"] != "match":
            warnings.append(f"Check religion before spreading with unit {unit['unit_id']}: {unit['alignment']}")
    context["science"] = science_window(data, horizon, integer(config.get("station_cap", len(cities))))
    if not any(len(g["options"]) > 1 for g in groups):
        return None, context
    model = dict(worlds=worlds, budgets=limits, groups=groups, metric=metric)
    if "target" in config:
        model["target"] = config["target"]
    return model, context
