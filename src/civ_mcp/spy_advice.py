"""One-step advice using only the current spy roster and the caller's estimates."""

from collections.abc import Iterable

from civ_mcp.lua.espionage import EXCLUSIVE_SPY_OPERATIONS, SPY_OPERATIONS
from civ_mcp.planning.search import fields, integer, require, solve


def validate_preferences(preferences: dict | None) -> None:
    if preferences is None:
        return
    require(isinstance(preferences, dict), "Expected estimates keyed by spy operation")
    for mission, estimate in preferences.items():
        require(mission in SPY_OPERATIONS, f"Unknown spy operation: {mission}")
        fields(estimate, ("value", "success_pct", "loss", "loss_pct"))
        for key, value in estimate.items():
            limit = 100 if key.endswith("_pct") else 2**53 - 1
            require(type(value) is int and 0 <= value <= limit,
                    f"{mission}.{key} must be an integer between 0 and {limit}")


def _targets(spies, alerts):
    occupied = {(s["current_mission"], integer(s["x"]), integer(s["y"])) for s in spies
                if s.get("status") == "on_mission" and s.get("current_mission") in EXCLUSIVE_SPY_OPERATIONS}
    slots = set()
    for spy in spies:
        if "holder" in spy:
            alerts.append(dict(kind="captive", owner=spy["owner"], holder=spy["holder"],
                               name=spy["name"], name_index=spy["name_index"]))
            continue
        if spy["status"] == "in_transit":
            continue
        uid = integer(spy["unit_id"])
        require(uid % 65536 not in slots, "Duplicate on-map spy slot")
        slots.add(uid % 65536)
        if spy["status"] == "escaping" or spy["is_escaping"] is True:
            alerts.append(dict(kind="escape_required", unit_id=uid, routes=spy["escape_routes"]))
            continue
        require(spy["is_escaping"] is False, "Unknown escape eligibility")
        if spy["status"] == "on_mission":
            require(spy["current_mission"] in SPY_OPERATIONS, "Unknown ongoing spy mission")
            continue
        if spy["status"] != "idle" or spy["current_mission"] != "none":
            alerts.append(dict(kind="unknown_status", unit_id=uid))
            continue
        if spy.get("needs_promotion") is True:
            alerts.append(dict(kind="promotion_available", unit_id=uid))
        require(isinstance(spy["unknown_ops"], list) and isinstance(spy["available_ops"], list)
                and isinstance(spy["mission_targets"], dict), "Missing spy operations")
        if spy["unknown_ops"]:
            alerts.append(dict(kind="eligibility_unknown", unit_id=uid, missions=spy["unknown_ops"]))
        for mission in spy["available_ops"]:
            require(mission in SPY_OPERATIONS and mission not in spy["unknown_ops"],
                    "Unknown or conflicting spy operation")
            if mission != "TRAVEL":
                host = integer(spy["city_owner"])
                require((mission == "COUNTERSPY") == (host == spy["local_player_id"]),
                        "Spy operation conflicts with city ownership")
            points = spy["mission_targets"].get(mission)
            require(isinstance(points, list) and points, "Missing spy mission targets")
            for x, y in points:
                if (mission, integer(x), integer(y)) not in occupied:
                    yield uid, mission, x, y


def advise(spies: list[dict], preferences: dict | None = None, *, promoted_this_turn: Iterable[int] = ()) -> dict:
    """Rank current options. Supply only full IDs promoted on this turn in the same game."""
    validate_preferences(preferences)
    require(isinstance(spies, list) and all(isinstance(s, dict) for s in spies), "Expected a spy roster")
    require(len({integer(s.get("local_player_id")) for s in spies}) <= 1, "Mixed spy rosters")
    promoted = {integer(uid) for uid in promoted_this_turn}
    report = dict(advisory=True, submitted=False, status="blocked", choices=[], recommendations=[],
                  alerts=[], expected_value=None, missing_preferences=[], preferences=preferences or {},
                  scope="Current listed targets only. Recheck after each assignment.")
    try:
        if any(s["game_over"] is not False for s in spies):
            return dict(report, reason="game_over")
        targets = sorted(_targets(spies, report["alerts"]))
    except (KeyError, TypeError) as exc:
        raise ValueError("Incomplete spy roster") from exc
    for alert in report["alerts"]:
        if alert["kind"] in {"escape_required", "unknown_status"}:
            return dict(report, reason=alert["kind"])

    # One resource per exclusive mission and tile. Scores stay integral until display.
    gains = {op: e["value"] * e["success_pct"] - e["loss"] * e["loss_pct"]
             for op, e in report["preferences"].items()}
    report["missing_preferences"] = sorted({op for _, op, _, _ in targets} - gains.keys())
    budgets, groups, lookup = {}, {}, {}
    warned = set()
    for uid, op, x, y in targets:
        gain = gains.get(op)
        row = dict(unit_id=uid, mission=op, target=[x, y],
                   expected_value=None if gain is None else gain / 100)
        report["choices"].append(row)
        # The game accepts this order but has cleared it during the next turn's
        # end sequence. Zero moves alone does not establish a promotion.
        if op == "COUNTERSPY" and uid in promoted:
            row["deferred"] = True
            if uid not in warned:
                warned.add(uid)
                report["alerts"].append(dict(
                    kind="counterspy_after_promotion", unit_id=uid, mission=op,
                    message="Counterspy assignments made on the promotion turn can end early. Recheck next turn.",
                ))
            continue
        if gain is None:
            continue
        options = groups.setdefault(str(uid), [dict(name="hold", gain=0)])
        if gain <= 0:
            continue
        key = f"{op}@{x},{y}"
        cost = {}
        if op in EXCLUSIVE_SPY_OPERATIONS:
            budgets[key] = cost[key] = 1
        options.append(dict(name=key, gain=gain, cost=cost))
        lookup[str(uid), key] = row
    if not groups:
        return dict(report, status="no_candidates" if preferences else "options_only")
    for options in groups.values():
        options.sort(key=lambda o: -o["gain"])
    result = solve(dict(metric="expected", worlds=[dict(name="estimates")], budgets=budgets,
                        groups=[dict(name=uid, options=options) for uid, options in groups.items()]))
    return dict(report, status=result["status"], stop_reason=result["stop_reason"],
                expected_value=None if result["lower"] is None else result["lower"] / 100,
                lower=result["lower"], upper=result["upper"], denominator=100,
                recommendations=[lookup[r["group"], r["choice"]] for r in result["policy"]
                                 if r["choice"] != "hold"])
