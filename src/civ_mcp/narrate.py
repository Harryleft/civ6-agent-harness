from __future__ import annotations

from collections import defaultdict
import json
import math

from civ_mcp import lua as lq
from civ_mcp.lua.unit_support import CHANNELS as SUPPORT_CHANNELS
from civ_mcp.lua.great_person_sites import PERSON_UNITS
from civ_mcp.render import (
    append_rows, append_section, belief_row, boost_suffix, fields, fragment, list_report, match,
    number, render_lines, research_option_row, research_turns, section, trade_suffix, yes_no_unknown,
)

_VICTORY_NAMES = {
    "VICTORY_TECHNOLOGY": "Science", "VICTORY_CONQUEST": "Domination", "VICTORY_CULTURE": "Culture",
    "VICTORY_RELIGIOUS": "Religious", "VICTORY_DIPLOMATIC": "Diplomatic", "VICTORY_SCORE": "Score",
}
_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}
_RES_MARKERS = {"strategic": "*", "luxury": "+"}
_NO_CURRENT_ITEM = "unknown (nonempty queue, native current item hash is zero)"
PRODUCTION_STATUS_TEXT = {"NONE": "nothing", "nothing": "nothing", "UNKNOWN": "unknown",
                          "QUEUE_CURRENT_ITEM_UNKNOWN": _NO_CURRENT_ITEM, "CORRUPTED_QUEUE": _NO_CURRENT_ITEM}


def _compact_row(*values: object) -> str:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def _compact_number(value: float) -> float | str:
    return value if math.isfinite(value) else str(value)


def _victory_number(value: float | int | None) -> str:
    return "unknown" if value is None else f"{value:g}"


def _w(cond: object, text: str) -> str:
    return text if cond else ""


def _shortfall(cost: float | int | None, balance: float | int | None, label: str) -> str:
    return f"{label} {number(cost - balance)}" if cost is not None and balance is not None and balance < cost else ""


def _label(value: str, prefix: str = "", *, case: str = "title") -> str:
    text = value.replace(prefix, "").replace("_", " ")
    return text.title() if case == "title" else text.lower() if case == "lower" else text


def _identity_line(civ_type: str | None, leader_type: str | None, indent: str = "") -> str:
    return f"{indent}Identity: civilization_type={civ_type or 'unknown'} | leader_type={leader_type or 'unknown'}"


def narrate_score_comparison(saved: dict | None, current: dict) -> str:
    if saved is None:
        return f"Score comparison: save-time score evidence unavailable (legacy checkpoint); current official GetScore: {current['official']}; category comparison unknown."
    before, after = saved["categories"], current["categories"]
    if before is None or after is None:
        detail = "positive-weight category comparison unknown (complete native evidence unavailable)."
    elif before == after:
        detail = "positive-weight categories unchanged." + _w(saved["official"] != current["official"], " Native total changed while the complete category vector stayed identical.")
    else:
        changes = [f"{k}: {before.get(k, 'unreported')} -> {after.get(k, 'unreported')}" for k in sorted(before.keys() | after.keys()) if before.get(k) != after.get(k)]
        detail = f"positive-weight categories changed: {'; '.join(changes)}."
    return f"Score comparison: official GetScore: {saved['official']} -> {current['official']}; {detail} Score evidence alone does not establish full world-state equality."


def _installments(rows):
    if rows is None:
        return "Active gold installments unknown"
    if not rows:
        return []
    def line(row):
        action = "Pay" if row["direction"] == "pay" else "Receive from"
        return (f"  {action} player {row['partner_id']}: {row['amount']} gold/turn"
                f" (from T{row['enacted_turn']}, {row['remaining_turns']} turns left)")
    return ["Active deals (treasury rates can lag new deals, do not count twice):", *map(line, rows)]


def narrate_overview(ov: lq.GameOverview) -> str:
    def score_lines():
        if ov.score_categories is None:
            return "Score categories (GetCategoryScore): unknown; complete native evidence unavailable."
        cats = "; ".join(f"{c.name} [{c.category_type}]: {c.score}" for c in ov.score_categories)
        ok = "matches official GetScore" if ov.score_category_total == ov.score else f"differs from official GetScore: {ov.score}; native aggregate and category readings are inconsistent"
        return [f"Score categories (GetCategoryScore, positive-weight): {cats}", f"Diagnostic category sum: {ov.score_category_total} ({ok})."]

    def religion_line():
        if ov.religions_max is None or ov.religions_founded is None:
            return f"Religion: {ov.our_religion or 'none reported'} (founded {number(ov.religions_founded)}/{number(ov.religions_max)})"
        if ov.religions_max <= 0:
            return None
        if ov.our_religion:
            return f"Religion: {ov.our_religion} ({ov.religions_founded}/{ov.religions_max} slots)"
        if ov.religions_founded >= ov.religions_max:
            return f"Religion: NONE — all {ov.religions_max} slots filled ({', '.join(f'{r.civ_name}: {r.religion_name}' for r in (ov.founded_religions or []))})"
        return f"Religion: none yet ({ov.religions_max - ov.religions_founded}/{ov.religions_max} slots remaining — Great Prophet needed)"

    def victory_line():
        if not ov.enabled_victories:
            return None
        enabled = sorted(_VICTORY_NAMES.get(key, key) for key in ov.enabled_victories if key)
        return "Victory: " + (", ".join(enabled) if enabled else "none enabled")

    def ranking_line():
        if not ov.rankings:
            return None
        scores = sorted([(ov.civ_name, ov.score), *((r.civ_name, r.score) for r in ov.rankings)], key=lambda x: x[1], reverse=True)
        return "Rankings: " + " > ".join(f"{n} {s}" for n, s in scores)

    speed = _w(ov.game_speed_name, f" | {ov.game_speed_name} speed{_w(ov.speed_cost_multiplier != 100, f' ({ov.speed_cost_multiplier}% costs)')}")
    breakdown = ", ".join(f"{n} {k}" for k, n in sorted((ov.unit_breakdown or {}).items(), key=lambda x: x[1], reverse=True))
    explored = ov.explored_land * 100 // ov.total_land if ov.total_land > 0 else 0
    return render_lines(
        f"Turn {ov.turn}{_w(ov.max_turns, f'/{ov.max_turns}')} | {ov.civ_name} ({ov.leader_name}) | Score: {ov.score}{_w(ov.difficulty, f' | {ov.difficulty}')}{speed}",
        f"Gold: {number(ov.gold)} ({'+' if ov.gold_per_turn >= 0 else ''}{number(ov.gold_per_turn)}/turn){_w(ov.gold_income > 0 or ov.total_maintenance > 0, f' | Income: {number(ov.gold_income)} | Maintenance: -{number(ov.total_maintenance)} (units: {number(ov.unit_maintenance)})')} | Science: {ov.science_yield:.1f} | Culture: {ov.culture_yield:.1f} | Faith: {number(ov.faith)} | Favor: {ov.diplomatic_favor} ({ov.favor_per_turn:+d}/turn)",
        _installments(ov.gold_installments),
        f"Research: {ov.current_research} | Civic: {ov.current_civic}",
        f"Cities: {ov.num_cities} | Population: {ov.total_population} | Units: {ov.num_units}{_w(ov.unit_breakdown, f' — {breakdown}')}",
        _identity_line(ov.civilization_type, ov.leader_type), score_lines,
        fragment(f"Explored: {explored}% of land ({ov.explored_land}/{ov.total_land} tiles)", ov.total_land > 0),
        religion_line, victory_line,
        fragment(f"Era: {ov.era_name} | Current age: {ov.current_age or 'unknown'}", bool(ov.era_name)),
        fragment(f"Era score: {ov.era_score} | Next-era thresholds (Dark: {ov.era_dark_threshold}, Golden: {ov.era_golden_threshold})", bool(ov.era_name)),
        ranking_line,
    )


def narrate_spies(roster: list[lq.SpyInfo | lq.CapturedSpy]) -> str:
    spies = [s for s in roster if not isinstance(s, lq.CapturedSpy)]
    captives = [s for s in roster if isinstance(s, lq.CapturedSpy)]
    if not roster:
        return "No spies available yet."

    def spy_row(s: lq.SpyInfo) -> str:
        rank = "Rank unknown" if s.rank is None else _RANK_NAMES.get(s.rank, f"Rank {s.rank}")
        loc = f"{s.city_name}{_w(s.city_owner == s.local_player_id, ' [own]')} ({s.x},{s.y})" if s.city_name != "none" else f"({s.x},{s.y})"
        if s.game_over:
            return (f"  id:{s.unit_id} [{rank}] {s.name} — {loc} | {s.status} | mission: {s.current_mission}"
                    + _w(s.mission_end_turn is not None, f" | scheduled T{s.mission_end_turn} (completion unverified)")
                    + _w(s.return_turn is not None, f" | scheduled return T{s.return_turn}"))
        if s.unit_id is None:
            return f"  [{rank}] {s.name} — in transit to {loc} | return_turn:{s.return_turn} | unit ID unavailable until arrival"
        routes = ", ".join(s.escape_routes) or "UNKNOWN"
        mission = s.current_mission
        if mission == "none" and s.status in ("unknown", "on_mission"):
            mission = "unknown"
        finish = s.mission_end_turn if s.mission_end_turn is not None else "unknown"
        def operation(name):
            plots = s.mission_targets.get(name, [])
            return " ".join([name, *(f"({x},{y})" for x, y in plots)])
        ops = ", ".join(map(operation, s.available_ops)) or ("unknown" if s.status == "unknown" or s.unknown_ops else "none")
        return (
            f"  id:{s.unit_id} [{rank}] {s.name} — at {loc} | moves:{s.moves} | xp:{s.xp if s.xp is not None else 'unknown'}"
            f"{_w(mission != 'none', f' | mission: {mission}')}"
            f"{_w(s.status == 'on_mission', f' | mission_end_turn:{finish}')}"
            f" | ops: {ops}"
            + (f" | promotion available: get_unit_promotions(unit_id={s.unit_id})" if s.needs_promotion and not s.game_over else "")
            + (" | eligibility unknown: " + ", ".join(s.unknown_ops) if s.unknown_ops else "")
            + f"{_w(s.is_escaping, f' ** [ESCAPING — needs escape route] ** routes: {routes}')}"
        )

    ready = {op for s in spies if s.unit_id is not None and s.status == "idle" and not s.is_escaping
             for op in s.available_ops}
    actions = []
    if any(s.is_escaping and s.escape_routes for s in spies):
        actions.append("  Escape: spy_action(unit_id, action='escape:<listed district>', target_x=0, target_y=0) — choose one legal route; route selection does not confirm completed travel.")
    if "TRAVEL" in ready:
        actions.append("  Travel: spy_action(unit_id, action='travel', target_x, target_y) — send spy to an eligible city center")
    if ready - {"TRAVEL"}:
        actions.append("  Mission: spy_action(unit_id, action=MISSION_TYPE, target_x, target_y) — choose a plot listed beside that mission in the current city")
    if actions:
        actions.insert(0, "\nActions:")
    def captive_row(s):
        prefix = "Held by us" if s.holder == s.local_player_id else f"Our spy held by player {s.holder}"
        return f"  {prefix}: {s.name} (owner {s.owner}, name index {s.name_index}, rank {s.rank})"

    return render_lines(fragment("GAME OVER", roster[0].game_over), f"Spies ({len(spies)}):", section(None, spies, spy_row), actions,
                        section("Captured spies:", captives, captive_row))


_SUPPORT_LABELS = {
    "ABILITY_MEDIC_HEAL": "nearby healing",
    "ABILITY_GRANT_MOVEMENT_BONUS": "land movement when starting nearby",
    "ABILITY_UNOBSTRUCTED_VIEW": "unobstructed view",
    "ABILITY_OBSERVATION_STRENGTH_BONUS": "siege range",
    "ABILITY_DRONE_GRANT_SIEGE_BONUS": "siege bombard strength",
}


def _support_text(u):
    channels = SUPPORT_CHANNELS.get(u.unit_type)
    if not channels or u.game_over:
        return ""
    listed = "unknown" if u.support_abilities is None else ", ".join(
        _SUPPORT_LABELS[name] for name in u.support_abilities if name in _SUPPORT_LABELS
    ) or "none listed"
    parts = [f"passive support: {listed}", f"base sight {number(u.support_base_sight)}"]
    for key in channels:
        rows = (u.support_candidates or {}).get(key)
        labels = []
        for row in rows or ():
            label = str(row["unit_id"]) + (" adjacent" if row["distance"] else " same tile")
            if key == "range":
                label += f" current range {number(row['current_range'])}"
            elif key == "bombard":
                label += f" bombard {number(row['bombard_combat'])}"
            labels.append(label)
        title = {"healing": "wounded", "movement": "land"}.get(key, key)
        parts.append(f"{title}: " + (", ".join(labels) or ("unknown" if rows is None else "none")))
    return " [" + ". ".join(parts[:2]) + ". Own candidates, effects unverified. " + ". ".join(parts[2:]) + "]"


def narrate_units(units: list[lq.UnitInfo], threats: list[lq.ThreatInfo] | None = None, trade_status: lq.TradeRouteStatus | None = None, *, compact: bool = False) -> str:
    if not units:
        return "No units."
    routes = {t.unit_id: t for t in (trade_status.traders if trade_status else []) if t.on_route}

    def air_defense(u: lq.UnitInfo | lq.ThreatInfo) -> str:
        if not (u.base_anti_air_strength or u.anti_air_strength or (isinstance(u, lq.UnitInfo) and u.air_cover_listed)):
            return ""
        cover = f" air cover listed:{yes_no_unknown(u.air_cover_listed)}" if isinstance(u, lq.UnitInfo) else ""
        return f" base AA:{number(u.base_anti_air_strength)} current AA:{number(u.anti_air_strength)}{cover}"

    def unit_row(u: lq.UnitInfo):
        strength = f"{_w(u.combat_strength != 0, f' CS:{number(u.combat_strength)}')}{_w(u.ranged_strength != 0, f' RS:{number(u.ranged_strength)}')}"
        ready = "unknown" if u.ready_to_move is None else str(u.ready_to_move).lower()
        t = routes.get(u.unit_id)
        route = f" [ON ROUTE: {t.route_origin} -> {t.route_dest} ({'Domestic' if t.is_domestic else 'International'})]" if t else ""
        upgrade = ""
        if u.can_upgrade:
            tgt = u.upgrade_target
            upgrade = (f" upgrade:{tgt} ({u.upgrade_cost}g)" if tgt else f" upgrade:(target unknown; {u.upgrade_cost}g)") if compact else (
                f" **CAN UPGRADE to {tgt} ({u.upgrade_cost}g)**" if tgt else f" **CAN UPGRADE (target unknown; {u.upgrade_cost}g)**"
            )
        elif u.can_upgrade is None:
            upgrade = " upgrade:unknown"
        elif u.upgrade_target or u.upgrade_reasons:
            upgrade = " upgrade blocked"
            if u.upgrade_target:
                upgrade += f" to {u.upgrade_target} ({u.upgrade_cost}g)"
            if u.upgrade_reasons:
                upgrade += " [" + " / ".join(u.upgrade_reasons) + "]"
        if u.upgrade_resource:
            cost = u.upgrade_resource
            upgrade += f" [{cost['amount']} {cost['resource']}, stock {cost['available']}]"
        moves = f"{number(u.moves_remaining)}/{number(u.max_moves)}"
        rel = (u.religion or "").replace("RELIGION_", "")
        charge_text = (f" park charges:{u.action_charges if u.action_charges is not None else 'unknown'}"
                       if u.unit_type in ("UNIT_NATURALIST", "UNIT_CANADA_MOUNTIE") else _w(u.action_charges, f" action charges:{u.action_charges}"))
        if u.unit_type == "UNIT_MISSIONARY":
            charge_text += f" spread charges:{u.spread_charges if u.spread_charges is not None else 'unknown'}"
            allowed = "unknown" if u.native_can_spread is None else str(u.native_can_spread).lower()
            charge_text += f" native spread:{allowed}"
        if u.unit_type == "UNIT_SOOTHSAYER":
            charge_text = f" disaster charges:{number(u.action_charges)}"
        elif u.unit_type == "UNIT_HERO_SINBAD":
            charge_text = f" raid charges:{number(u.action_charges)}"
        elif u.unit_type.startswith("UNIT_HERO_"):
            charge_text = f" action charges:{number(u.action_charges)}" if u.action_charges is not None else ""
        raid_cost = (f" coastal raid base move cost:{number(u.advanced_coastal_raid_cost)}"
                     if u.unit_type == "UNIT_OTTOMAN_BARBARY_CORSAIR" else "")
        levies = (f" adjacent levied units:{number(u.adjacent_levied_units)}" if u.unit_type == "UNIT_HUNGARY_BLACK_ARMY" else "")
        build_text = _w(u.build_charges > 0 or u.unit_type == "UNIT_MILITARY_ENGINEER", f" charges:{u.build_charges}")
        if u.unit_type in PERSON_UNITS:
            if u.unit_type == "UNIT_GREAT_MERCHANT":
                build_text = f" build charges:{u.build_charges}"
            label = "action" if u.unit_type in {"UNIT_GREAT_GENERAL", "UNIT_GREAT_PROPHET"} else "activation"
            charge_text = f" {label} charges:{u.action_charges if u.action_charges is not None else 'unknown'}"
        if u.embarked or u.unit_type == "UNIT_HELICOPTER":
            charge_text += " embarked:" + ("unknown" if u.embarked is None else str(u.embarked).lower())
        heal_charges = ""
        if u.unit_type == "UNIT_GURU":
            remaining = u.religious_heal_charges
            heal_charges = f" religious heal charges:{remaining if remaining is not None else 'unknown'}"
        siege = ""
        if s := u.siege:
            siege = (f" bombard:{number(s['bombard'])} range:{number(s['attack_range'])}"
                     f" Expert Crew:{yes_no_unknown(s['expert_crew'])} Forward Observers:{yes_no_unknown(s['forward_observers'])}")
        air = ""
        if u.air_status is not None:
            reach, activity = u.air_status["attack_range"], u.air_status["intercept_activity"]
            air = (f" air attack range:{reach if reach is not None else 'unknown'}"
                   f" intercept activity:{str(activity).lower() if activity is not None else 'unknown'}")
            air += f" base:{u.air_base or 'unknown'}"
        if u.unit_type == "UNIT_AIRCRAFT_CARRIER":
            planes = u.carried_aircraft
            air = f" aircraft:{len(planes) if planes is not None else 'unknown'}/{number(u.air_slots)}"
            if planes:
                air += " [owner:id " + ", ".join(f"{owner}:{uid}" for owner, uid in planes) + "]"
        raider = ""
        if u.naval_raider_passives is not None:
            flags = u.naval_raider_passives
            reported = ", ".join(name.upper() for name, active in flags.items() if active)
            status = "unknown" if None in flags.values() else reported or "none reported"
            raider = f" raider passives:{status}"
            if flags["stealth"]:
                raider += " (enemy detection unknown)"
        elif u.unit_type == "UNIT_DESTROYER":
            raider = f" passive see-hidden:{yes_no_unknown(u.has_see_hidden)}"
        condition = _w(u.activity, f" activity:{u.activity}")
        if u.unit_type == "UNIT_HERO_MULAN" or (u.fortify_turns is not None and (u.fortify_turns > 0 or u.ready_to_move is False)):
            condition += f" fortify turns:{number(u.fortify_turns)}"
        if u.ranged_attack:
            condition += f" range:{number(u.ranged_attack['range'])} base sight:{number(u.ranged_attack['base_sight_range'])}"
        if not u.game_over and (u.combat_strength or u.ranged_strength or u.ranged_attack or u.air_status):
            condition += f" attacks left:{number(u.attacks_remaining)}"
        if upkeep := u.base_resource_upkeep:
            condition += f" base upkeep:{upkeep['amount']} {upkeep['resource']}/turn, stock:{number(upkeep['available'])}"
        if u.movement_passives:
            if u.movement_passives["clear_terrain_start"]:
                condition += " clear-terrain start movement bonus"
            if u.movement_passives["ignore_zoc"] and u.naval_raider_passives is None:
                condition += " ignore ZOC"
        details = (
            f"{air}{condition}{siege}"
            f"{air_defense(u)}"
            f"{build_text}"
            f"{charge_text}{heal_charges}{raider}{raid_cost}{levies}{_support_text(u)}"
            f"{_w(u.unit_type.startswith('UNIT_HERO_') or u.unit_type == 'UNIT_QUESTING_KNIGHT', f' lifespan:{number(u.lifespan_remaining)}')}"

            f"{_w(u.religion, f' [{rel}]')}"
            f"{_w(u.health < u.max_health, f' [HP: {u.health}/{u.max_health}]')}{_w(u.moves_remaining == 0, ' (no moves)')}"
            f"{_w(not compact, f' [ready:{ready}]')}{route}{_w(u.needs_promotion, ' **NEEDS PROMOTION**')}{upgrade}"
        )
        row = _compact_row(u.unit_id, u.unit_index, u.name, u.unit_type, [u.x, u.y], f"{number(u.combat_strength)}/{number(u.ranged_strength)}", moves, ready, details.strip()) if compact else (
            f"  {u.name} ({u.unit_type}) at ({u.x},{u.y}) —{strength} moves {moves}{details} [id:{u.unit_id}, idx:{u.unit_index}]"
        )
        if u.unit_type in ("UNIT_NATURALIST", "UNIT_CANADA_MOUNTIE") and not u.game_over:
            sites = "unknown" if u.park_candidates is None else "none"
            if u.park_candidates:
                sites = " / ".join(f"city {s['city_id']} " + " ".join(f"({x},{y})" for x,y in s['tiles'])
                                    for s in u.park_candidates)
            row += f"\n    >> designate_park here: {yes_no_unknown(u.can_designate_park)}. Candidate diamonds: {sites}"
        builds = u.valid_improvements or []
        actions = []
        if u.unit_type in {"UNIT_MILITARY_ENGINEER", "UNIT_BUILDER"}:
            actions = [name.lower() for name in builds if not name.startswith("IMPROVEMENT_")]
            builds = [name for name in builds if name.startswith("IMPROVEMENT_")]
        def target_label(tgt):
            label = "AIR PILLAGE" if tgt.startswith("air_pillage@") else "ATTACKABLE TILE (visible hostile occupants)"
            return f"    >> {label}: {tgt}"

        priority = []
        if u.unit_type == "UNIT_SPEC_OPS" and not u.game_over:
            if u.priority_targets is None:
                priority.append("    >> Priority targets unknown")
            else:
                for t in u.priority_targets:
                    priority.append(f"    >> {t['unit_type']} (owner {t['owner']}, id {t['id']}, {t['hp']} HP): "
                                    f"unit priority-target {u.unit_id} {t['x']} {t['y']}")
        rebase = ""
        if u.rebase_targets_known is not None and not u.game_over:
            bases = ", ".join(f"({x},{y})" for x, y in u.rebase_targets)
            rebase = "    >> REBASE: " + (bases or ("none" if u.rebase_targets_known else "unknown"))
        return [row, *priority, fragment(rebase, bool(rebase)), section(None, u.targets or [], target_label),
                fragment(f"    >> Can build: {', '.join(builds)}", bool(builds)),
                fragment(f"    >> unit_action: {', '.join(actions)}", bool(actions))]

    def ship_marker(t):
        if t.unit_type == "UNIT_GALLEON":
            return f" [id:{t.unit_id}, {t.galleon_role or 'role unknown'}]"
        return ""

    def threat_blocks():
        if not threats:
            return None
        by_owner = defaultdict(list)
        for th in threats:
            by_owner[th.owner_id].append(th)
        owners = sorted(by_owner, key=lambda oid: (0 if oid == 63 else 1, -len(by_owner[oid])))
        owner_lbl = lambda oid: "Barbarian" if oid == 63 else f"{by_owner[oid][0].owner_name}{' (city-state)' if by_owner[oid][0].is_city_state else ''}"
        return ["", f"Nearby threats ({len(threats)}):", section(None, owners, lambda oid: [
            f"  {owner_lbl(oid)} ({len(by_owner[oid])} unit{_w(len(by_owner[oid]) != 1, 's')}):",
            section(None, sorted(by_owner[oid], key=lambda t: t.distance), lambda t: f"    {t.unit_type} at ({t.x},{t.y}) — CS:{number(t.combat_strength)}{_w(t.ranged_strength != 0, f' RS:{number(t.ranged_strength)}')}{air_defense(t)} HP:{t.hp}/{t.max_hp} ({t.distance} tiles away){ship_marker(t)}"),
        ])]

    legend = "JSON rows: [id,idx,name,type,[x,y],CS/RS,moves,ready,details]; HP omitted=full; upgrade:<target>=CAN UPGRADE."
    if compact and any(u.can_upgrade is None for u in units):
        legend += " upgrade:unknown=unverified."
    return render_lines(fragment("GAME OVER", units[0].game_over), f"{len(units)} units:", fragment(legend, compact), section(None, units, unit_row), threat_blocks)


def narrate_builder_tasks(report: lq.BuilderTaskReport) -> str:
    tasks, builders = report.tasks, report.builders
    ready = [b for b in builders if b.ready is True]
    builders_sec = section(f"BUILDERS ({len(builders)}):", builders, lambda b: f"  id:{b.unit_id} at ({b.x},{b.y}) — {b.charges} charges, {b.moves:g} moves; native ready {yes_no_unknown(b.ready)}", when=bool(builders) or bool(tasks))
    header = [
        f"=== BUILDER TASKS ({len(tasks)} tasks, {len(ready)} native-ready builders) ===" if report.rows_complete else f"Builder report incomplete. Confirmed rows: {len(tasks)} tasks, {len(builders)} builders.",
        fragment("Resource advice incomplete: native resource visibility unknown; safe terrain and repair candidates retained.", report.resource_visibility_known is not True),
        "Advisory candidates; confirm current native eligibility before acting.",
        fragment("No builders with charges available.", report.rows_complete and not builders),
    ]
    if not tasks:
        return render_lines(header, "No improvement candidates identified in your territory." if report.rows_complete and report.resource_visibility_known is True else "No confirmed improvement candidates identified; resource advice is incomplete.", fragment("", bool(builders)), builders_sec)
    def task_row(t: lq.BuilderTask) -> str:
        if t.resource_class == "builder_action":
            target = f" {t.resource}" if t.resource else ""
            city = f" city:{t.city_name}" if t.city_name else ""
            return f"  ({t.x},{t.y}): {t.improvement.lower()}{target}{city} [builder id:{t.nearest_builder_id}] {t.eligibility_note}"
        if t.eligibility_note == "NATIVE_ADJACENT_TILE_ELIGIBLE":
            return f"  ({t.x},{t.y}): from adjacent tile, unit improve {t.nearest_builder_id} {t.improvement} --x {t.x} --y {t.y} {t.eligibility_note}"
        if t.resource_class == "pillaged":
            act = f"repair {t.resource}"
        elif t.resource_class == "damaged_route":
            act = "repair_route"
        elif t.improvement == "UNKNOWN":
            act = f"{t.resource} — improvement unknown"
        else:
            verb = "replace existing improvement with" if t.resource_class == "replacement" else "build"
            act = f"{_w(t.resource, f'{t.resource} — ')}{verb} {t.improvement.removeprefix('IMPROVEMENT_')}"
        nearest = f" — nearest builder id:{t.nearest_builder_id}, hex distance {t.distance} (reachability unknown)" if t.nearest_builder_id >= 0 else ""
        return f"  ({t.x},{t.y}): {act} [city: {t.city_name}]{nearest}; {t.eligibility_note}"
    return render_lines(header, "Terrain/resource mapping is advisory; no remote operation checks. Distances are geometric, not path or reachability.", section(None, tasks, task_row), "", builders_sec)


def narrate_cities(cities: list[lq.CityInfo], distances: list[str] | None = None, *, compact: bool = False) -> str:
    if not cities:
        return "No cities."

    def city_row(c: lq.CityInfo):
        bldg = PRODUCTION_STATUS_TEXT.get(c.currently_building, c.currently_building)
        prod = f"Building: {bldg}{_w(bldg != 'nothing' and c.production_turns_left > 0, f' ({c.production_turns_left} turns)')}"
        if bldg == "UNIT_TRADER" and c.production_turns_left < 0:
            prod = "Queued: UNIT_TRADER (ETA unconfirmed, check trade capacity)"
        if c.queue_size is not None and c.queue_size > 1:
            prod += f" | {c.queue_size} orders (city queue {c.city_id})"
        strength = number(c.defense_strength)
        defense = match(
            (c.wall_max_hp > 0, f" | Walls {c.wall_hp}/{c.wall_max_hp} Garrison {c.garrison_hp}/{c.garrison_max_hp} Def:{strength}"),
            (c.garrison_max_hp > 0, f" | HP:{c.garrison_hp}/{c.garrison_max_hp} Def:{strength}"),
            (c.defense_strength > 0, f" | Def:{strength}"), default="",
        )
        gar = c.garrison_unit.replace("UNIT_", "") if c.garrison_unit else "none"
        defense += f" Gar:{gar}" if defense else f" | Gar:{gar}"
        loy = ""
        falling = c.loyalty_per_turn is not None and c.loyalty_per_turn < 0
        if falling or c.loyalty is None or c.loyalty < 75 or c.loyalty_per_turn is None or c.loyalty_max is None:
            trend = "unknown" if c.loyalty_per_turn is None else f"{c.loyalty_per_turn:+.1f}"
            flip = ""
            if falling and c.turns_to_loyalty_flip is not None and c.turns_to_loyalty_flip > 0:
                flip = f", flips in {c.turns_to_loyalty_flip} turns"
            loy = f" | !! Loyalty: {number(c.loyalty)}/{number(c.loyalty_max)} ({trend}/turn{flip})"
        rate = f"food surplus {'+' if c.food_surplus >= 0 else ''}{number(c.food_surplus)}"
        if c.food_surplus < 0:
            if c.turns_to_starvation is None:
                forecast = "population-loss forecast unknown"
            elif c.turns_to_starvation < 0:
                forecast = "no population loss currently predicted"
            else:
                forecast = f"population loss in {c.turns_to_starvation}t"
            growth = f"food deficit ({rate}; {number(c.food_stored)} stored; {forecast})"
        elif c.turns_to_grow > 0:
            gain = None if c.growth_multiplier is None else c.food_surplus * c.growth_multiplier
            signed_gain = ('+' if gain is not None and gain >= 0 else '') + number(gain)
            growth = f"{number(c.food_stored)}/{c.growth_threshold} food ({c.turns_to_grow}t, growth food/t {signed_gain}, {rate})"
        else:
            growth = f"no growth currently predicted ({rate})"
        rel = "none (id:-1)" if c.religion_majority_id == -1 else (f"{c.religion_majority_name or 'name unknown'} (id:{c.religion_majority_id})" if c.religion_majority_id is not None else "unknown")
        row = _compact_row(
            c.city_id, c.name, c.population, [c.x, c.y], [_compact_number(v) for v in (c.food, c.production, c.gold, c.science, c.culture, c.faith)],
            _compact_number(c.housing), c.amenities, growth, prod.removeprefix("Building: "), (defense + loy).removeprefix(" | "), rel,
        ) if compact else (
            f"  {c.name} (pop {c.population}) at ({c.x},{c.y}) — Food {number(c.food)} Prod {number(c.production)} Gold {number(c.gold)} Sci {number(c.science)} Cul {number(c.culture)} Faith {number(c.faith)} | "
            f"Housing {number(c.housing)} Amenities {c.amenities} | Growth: {growth} | {prod}{defense}{loy} | Religion:{rel} [id:{c.city_id}]"
        )
        warn = match(
            (c.food_surplus == 0 and c.turns_to_grow <= 0, "    !! STAGNANT: 0 food surplus; cause not established by this query"),
            (c.turns_to_grow > 15, f"    !! SLOW GROWTH: {c.turns_to_grow} turns to next pop; inspect food, housing and native growth modifiers"),
        )
        power = ""
        if (p := c.power) is not None:
            status = ("no demand" if p.required == 0 else "insufficient" if not p.fully_powered
                      else "supplied by project" if p.by_project else "fully supplied")
            power = (f"    Power: {status} | required {number(p.required)}"
                     f" | free {number(p.free)} | temporary {number(p.temporary)}")

        def district_label(location):
            kind, _, xy = location.partition("@")
            label = f"{kind.removeprefix('DISTRICT_')}({xy})"
            if c.completed_districts is None or location not in c.completed_districts:
                return label + " [completion unconfirmed]"
            return label + " [complete]"

        dists = " ".join(district_label(location) for location in c.districts or [])
        damaged = [*(c.pillaged_districts or []), *(c.pillaged_buildings or [])]
        repairing = c.currently_building if c.currently_building in damaged else None
        pillaged = [v.split("_", 1)[-1] for v in damaged if v != repairing]
        p_tiles = [v.replace("@", " (") + ")" + (" [visible hostile occupant]" if v in c.occupied_repairs else "")
                   for v in (c.pillaged_improvements or [])]
        res = [v.replace("@", " (") + ")" for v in (c.unimproved_resources or [])]
        repair_hint = "" if c.game_over else f" (check city production {c.city_id} for repair eligibility)"
        tile_hint = "" if c.game_over else " (check builder eligibility before repair)"
        tgt_lbl = "RANGED TARGET TILE (visible hostile occupants)" if c.attack_targets_known is True else "UNVERIFIED TARGET TILE"
        return [
            row, "" if c.game_over else warn, power,
            fragment("    City ranged targets: unknown (native observation unavailable)", not c.game_over and c.attack_targets_known is False),
            section(None, c.attack_targets or [], lambda t: f"    >> {tgt_lbl}: {t}"),
            fragment(f"    Districts: {dists}", bool(c.districts)),
            fragment(f"    Buildings: {', '.join(c.buildings or [])}", bool(c.buildings)),
            fragment(f"    Repair in progress: {(repairing or '').split('_', 1)[-1]}", bool(repairing)),
            fragment(f"    !! PILLAGED: {', '.join(pillaged)}{repair_hint}", bool(pillaged)),
            fragment(f"    !! PILLAGED TILES: {', '.join(p_tiles)}{tile_hint}", bool(c.pillaged_improvements)),
            fragment("    Resource advice incomplete: native resource visibility unknown.", c.resource_visibility_known is False),
            fragment(f"    Unimproved owned resources (eligibility unchecked): {', '.join(res)}", bool(c.unimproved_resources)),
            fragment(f"    Archaeology sites (not builder tasks): {', '.join(c.archaeology_sites or [])}", bool(c.archaeology_sites)),
        ]

    return render_lines(
        fragment("GAME OVER — city history", cities[0].game_over),
        f"{len(cities)} cities:",
        fragment("Religion majority: InGame native getter; GameCore freshness unverified.", any(c.religion_majority_source == "InGame" for c in cities)),
        fragment("JSON rows: [id,name,pop,[x,y],[Food,Prod,Gold,Sci,Cul,Faith],Housing,Amenities,Growth,Building,Defense/Loyalty,Religion].", compact),
        section(None, cities, city_row), fragment("", bool(distances)),
        section("City Distances:", distances or [], lambda d: f"  {d}", when=bool(distances)),
    )


def narrate_pathing_estimate(est: lq.PathingEstimate) -> str:
    if est.source == "native_position":
        return "Unit is already at the destination. No movement required."
    summary = match(
        (est.turns is None, "Path/reachability unknown: native observation missing or inconsistent."),
        (est.turns == -2, "Unit has no moves remaining this turn."),
        (est.turns == -1 and est.source == "native", "No native path returned for the currently visible destination."),
        (est.turns is not None and est.turns < 0, "No native path to the destination returned. It may be in fog, behind foreign borders, or blocked by impassable terrain."),
        (est.source == "native", lambda: f"Native path preview: destination labeled {'current turn' if est.turns == 0 else f'{est.turns} future turn(s)'}; {est.reachable_this_turn}/{est.total_tiles} path tiles labeled current turn (includes origin)."),
        default=lambda: f"Legacy heuristic preview: ~{est.turns} turns; {est.total_tiles} path tiles, {est.reachable_this_turn} in the geometric/reachable set. Actual movement eligibility unknown.",
    )
    fact = lambda v: "unknown" if v is None else (str(v).lower() if isinstance(v, bool) else (f"{v:g}" if isinstance(v, (int, float)) else str(v)))
    has_path = est.turns is not None and est.turns >= 0 and any(est.waypoints)
    return render_lines(
        summary,
        fragment("  Path preview: " + " -> ".join(est.waypoints), has_path),
        fragment("  Native turn labels (1=current): " + " -> ".join(map(str, est.path_turns or [])), has_path and bool(est.path_turns)),
        fragment(f"  Movement facts: moves={fact(est.moves_remaining)}, effective_moves={fact(est.movement_moves_remaining)}, ZOC={fact(est.moved_into_zoc)}, busy={fact(est.game_core_busy)}, target_can_start={fact(est.can_start_target)}, flags={fact(est.move_flags)}.", est.source == "native"),
        fragment(f"  Observation: {est.observation_reason}.", est.source == "native" and bool(est.observation_reason)),
        fragment("  ZOC records entry this turn; it alone does not establish whether this move can execute.", est.source == "native"),
        fragment("  Preview does not guarantee displacement or route: move submits the destination and flags; the engine chooses the executed route. Read back the result.", est.source == "native" or (est.turns is not None and est.turns >= 0)),
    )


def narrate_combat_estimate(est: lq.CombatEstimate) -> str:
    return render_lines(
        f"Native combat preview ({'Ranged' if est.is_ranged else 'Melee'}):",
        f"  {est.attacker_type} (CS:{est.attacker_cs}, HP:{est.attacker_hp}) vs {est.defender_type} (CS:{est.defender_cs}, HP:{est.defender_hp})",
        f"  Modifiers: {', '.join(est.modifiers) if est.modifiers else 'none'}",
        f"  Est damage to defender: ~{est.est_damage_to_defender}",
        fragment(f"  Est damage to attacker: ~{est.est_damage_to_attacker}", not est.is_ranged),
        fragment("  -> LIKELY KILL", not est.defender_type.startswith("DISTRICT_") and est.est_damage_to_defender >= est.defender_hp),
        fragment("  -> WARNING: attacker likely dies!", est.est_damage_to_defender < est.defender_hp and not est.is_ranged and est.est_damage_to_attacker >= est.attacker_hp),
    )


def narrate_city_production(options: list[lq.ProductionOption]) -> str:
    if not options:
        return "No production options available."

    def fmt_q(q) -> str:
        cur = "gold" if q.currency == "YIELD_GOLD" else "faith"
        price = number(q.cost) if q.cost is not None else "unavailable"
        st = {True: "can buy", False: "cannot buy", None: "eligibility unknown"}[q.can_purchase]
        bal = f"; balance {number(q.balance)}" if q.balance is not None else "; balance unknown"
        rsn = "; " + "; ".join(q.reasons).replace("[NEWLINE]", " / ").replace("\n", " / ") if q.reasons else ""
        return f"{cur} {price} [{st}{bal}{_shortfall(q.cost, q.balance, '; shortfall')}{rsn}]"

    def fmt_opt(o: lq.ProductionOption) -> str:
        buys = [fmt_q(q) for q in o.purchases]
        if not o.purchases and o.gold_cost >= 0:
            buys.append(f"gold {number(o.gold_cost)} [eligibility unknown; legacy price only]")
        prod = (
            f"production {number(o.cost)}{f', {o.turns} turns' if o.turns is not None else ', turns unknown'}, invested {number(o.production_progress)}"
            if o.can_produce is True else ("production unavailable" if o.can_produce is False else "production eligibility unknown")
        )
        if o.can_produce is not True and (o.production_progress is not None or o.cost is not None):
            prod += f", invested {number(o.production_progress)}, current cost {number(o.cost)}"
        if o.strategic_cost:
            cost = o.strategic_cost
            subject = "project start" if o.category == "PROJECT" else "new unit"
            prod += f", {subject} requires {number(cost['amount'])} {cost['resource']} (stock {number(cost['available'])})"
        if o.max_player_instances is not None:
            prod += f", player limit {o.max_player_instances}"
        rules = o.production_rules or {}
        if rules.get("prerequisites"):
            prod += ", rule prerequisites (check status) " + " + ".join(rules["prerequisites"])
        if rules.get("any_building"):
            prod += ", requires one of " + " or ".join(rules["any_building"])
        if rules.get("excludes"):
            prod += ", mutually exclusive with " + " / ".join(rules["excludes"])
        if rules.get("consumes_building"):
            prod += ", completion removes matching buildings " + " / ".join(rules["consumes_building"])
        for yield_type, percent in rules.get("production_to_yield_percent", {}).items():
            prod += f", conversion rule {percent}% of production to {yield_type}"
        for key in ("name", "description"):
            if rules.get(key):
                prod += ", " + rules[key].replace("[NEWLINE]", " / ").replace("\n", " / ")
        if o.resource_upkeep:
            prod += f", upkeep {o.resource_upkeep['amount']} {o.resource_upkeep['resource']}/turn"
        if o.population_rule:
            pop = o.population_rule
            prod += f", population {number(pop['current'])} (minimum {number(pop['minimum'])})"
            prod += f", expected population change on creation {number(pop['change_on_creation'])}"
        if o.production_reasons:
            prod += ", " + " / ".join(o.production_reasons).replace("[NEWLINE]", " / ").replace("\n", " / ")
        if o.base_cost is not None and o.base_cost != o.cost:
            prod += f", static base {number(o.base_cost)}"
        if o.resume_site is not None and o.can_produce is True:
            prod += f", resume at ({o.resume_site})"
        return f"  {o.item_name}{_w(o.is_repair, ' [REPAIR]')}{_w(o.is_repair and o.repair_x is not None, f' at ({o.repair_x},{o.repair_y})')} ({prod}{_w(buys, '; ' + '; '.join(buys))})"

    groups = (
        ("Units:", [o for o in options if o.category == "UNIT" and not o.is_repair]),
        ("Buildings:", [o for o in options if o.category == "BUILDING" and not o.is_repair]),
        ("Districts:", [o for o in options if o.category == "DISTRICT" and not o.is_repair]),
        ("Projects:", [o for o in options if o.category == "PROJECT"]),
        ("Repairs:", [o for o in options if o.is_repair]),
    )
    return render_lines(*(section(h, rows, fmt_opt, when=bool(rows)) for h, rows in groups))


def narrate_map(tiles: list[lq.TileInfo]) -> str:
    def tile_row(t: lq.TileInfo) -> str:
        res = f"[{t.resource.replace('RESOURCE_', '')}{_RES_MARKERS.get(t.resource_class, '')}]" if t.resource else None
        imp = f"({t.improvement.replace('IMPROVEMENT_', '')}{_w(t.is_pillaged, ' PILLAGED')})" if t.improvement else None
        yields = (
            "{" + f"F:{number(t.yields[0])} P:{number(t.yields[1])}{_w(t.yields[2] != 0, f' G:{number(t.yields[2])}')}"
            + "".join(f" {lbl}:{number(v)}" for lbl, v in zip(("S", "C", "Fa"), t.yields[3:]) if v != 0) + "}"
        ) if t.yields else None
        owner = "" if t.owner_id is None or t.owner_id < 0 else (f" (owned by {t.owner_name.replace(':CS', ' [City-State]')})" if t.owner_name else f" (owned by player {t.owner_id})")
        route = "Railroad" if t.route_type == 4 else "Road"
        if t.is_route_pillaged is not False:
            route += " PILLAGED" if t.is_route_pillaged else " damage unknown"
        terrain = fields(
            t.terrain.replace("TERRAIN_", ""), fragment("Hills", t.is_hills), fragment((t.feature or "").replace("FEATURE_", ""), bool(t.feature)),
            res, fragment("River", t.is_river), fragment("Coast", t.is_coastal), fragment("FreshWater", t.is_fresh_water and not t.is_river),
            imp, fragment(f"({route})", t.route_type is not None and t.route_type >= 0),
            fragment(f"[{(t.district or '').replace('DISTRICT_', '')}]", bool(t.district)), yields, sep=" ",
        )
        return (
            f"  ({t.x},{t.y}): {terrain}{owner}{_w(t.visibility == 'revealed', ' [fog]')}"
            f"{_w(t.movement_cost is not None and t.movement_cost > 1, f' [mv:{t.movement_cost}]')}"
            + (f" [my: {', '.join(t.own_units or [])}]" if t.own_units else "")
            + (f" **[{', '.join(t.units or [])}]**" if t.units else "")
        )

    return list_report(
        tiles, "No tiles.", f"{len(tiles)} tiles:", tile_row,
        before="Yield source: GameCore_Tuner Plot:GetYield; modifier completeness/native age unverified; not interchangeable with InGame city-worked yields. Fog withholds current ownership, resources, features, infrastructure and yields. Within yield blocks, unlisted G/S/C/Fa=0; no yield block=unknown.",
    )


def narrate_strategic_map(data: lq.StrategicMapData) -> str:
    dirs = ("NE", "E", "SE", "SW", "W", "NW")

    def fb_row(fb: lq.FogBoundary) -> str:
        labels = [dirs[i] if i < 6 else f"D{i}" for i in range(len(fb.fog_distances))]
        boundary_labels = {-2: "edge", -1: "clear"}
        parts = [f"{lbl}:{boundary_labels.get(d, d)}" for lbl, d in zip(labels, fb.fog_distances)]
        explore = [lbl for lbl, d in zip(labels, fb.fog_distances) if 1 <= d <= 5]
        return f"  {fb.city_name} ({fb.city_x},{fb.city_y}): {' '.join(parts)}" + (f" <- EXPLORE {'/'.join(explore)}!" if explore else "")

    lux = [r for r in data.unclaimed_resources if "LUXURY" in r.resource_class]
    strat = [r for r in data.unclaimed_resources if "STRATEGIC" in r.resource_class]
    return render_lines(
        "=== STRATEGIC MAP ===", "",
        section("FOG BOUNDARIES (hexes to unexplored; edge = map boundary; clear = first 15 hexes revealed):", data.fog_boundaries, fb_row),
        fragment("\nUNCLAIMED RESOURCES (currently visible, unowned):", bool(lux or strat)),
        section(None, lux, lambda r: f"  {r.resource_type.replace('RESOURCE_', '')}+ at ({r.x},{r.y}) — luxury"),
        section(None, strat, lambda r: f"  {r.resource_type.replace('RESOURCE_', '')}* at ({r.x},{r.y}) — strategic"),
        fragment("\nNo data available.", not (lux or strat) and not data.fog_boundaries),
    )


def narrate_settle_candidates(candidates: list[lq.SettleCandidate]) -> str:
    water_names = {"fresh": "fresh water", "coast": "coast", "none": "no water"}
    text = lambda v: "unknown" if v is None else str(v)

    def candidate_row(indexed):
        i, c = indexed
        owner = "unknown" if c.owner_id is None else ("unclaimed" if c.owner_id == -1 else str(c.owner_id))
        res = [f"[{v.split(':', 1)[0]}] {v.split(':', 1)[1]}" if ":" in v else v for v in (c.resources or [])]
        return [
            f"  #{i} ({c.x},{c.y}): F:{text(c.total_food)} P:{text(c.total_prod)} — {water_names.get(c.water_type, c.water_type)}, revealed defense terrain:{c.defense_score}; owner {owner}, visible now {yes_no_unknown(c.visible_now)}; native loyalty warning {_victory_number(c.loyalty_pressure)}{_w(c.resource_visibility_known is not True, '; resource observations incomplete')}",
            fragment(f"     Current observed subtotal F:{text(c.observed_food_subtotal)} ({c.food_observed_tiles}/{c.dynamic_tiles_total} tiles), P:{text(c.observed_prod_subtotal)} ({c.production_observed_tiles}/{c.dynamic_tiles_total}); resource observations {c.resource_observed_tiles}/{c.dynamic_tiles_total}; visible tiles {c.current_visible_tiles}/{c.dynamic_tiles_total}.", c.dynamic_tiles_total is not None),
            fragment(f"     {', '.join(res)}", bool(c.resources)),
        ]

    return list_report(
        candidates, "No settlement terrain candidates confirmed in the requested scope.",
        f"{len(candidates)} settlement terrain possibilities (unranked; terrain alone does not establish founding eligibility):",
        candidate_row, indexed=True,
        before="Current F/P totals cover the revealed radius-3 footprint only when every tile is observed. Fogged dynamic yields/resources stay unknown; subtotals are current observations, not worked-city or net yields. Center ownership may be unknown; loyalty is the native settler warning, not a full forecast.",
    )


def resource_plot_description(resource) -> str:
    owner = "unknown" if resource.owner_id is None else ("unclaimed" if resource.owner_id == -1 else f"player {resource.owner_id}")
    return f"owner {owner}; visible now {yes_no_unknown(resource.visible_now)}; facility {resource.improvement_type or 'unknown'}; pillaged {yes_no_unknown(resource.pillaged)}; work unit {resource.work_unit or 'unknown'} (type hint, eligibility unchecked)"


def narrate_empire_resources(stockpiles: list[lq.ResourceStockpile], owned: list[lq.OwnedResource], nearby: list[lq.NearbyResource], luxuries: dict[str, int], *, visibility_known: bool | None = None) -> str:
    if not stockpiles and not owned and not nearby and not luxuries:
        return "No resources found in the completed empire resource scan." if visibility_known is True else "Resource scan incomplete/unknown; no complete resource absence established."
    cls_prefix = {"strategic": "S", "luxury": "L", "bonus": "B"}

    def stockpile_row(s: lq.ResourceStockpile) -> str:
        details = fields(fragment(f"income {s.per_turn}", s.per_turn > 0), fragment(f"import {s.imported}", s.imported > 0), fragment(f"demand {s.demand}", s.demand > 0),
                         f"reserved for production {number(s.reserved)}", sep=", ")
        return f"  {s.name}: {s.amount}/{s.cap} ({s.per_turn - s.demand:+d}/turn){_w(details, f' [{details}]')}"

    sections = (("strategic", "Strategic Tiles"), ("luxury", "Luxury Tiles"), ("bonus", "Bonus Tiles"), ("artifact", "Archaeology Sites"), ("unknown", "Other Resource Observations"))
    return render_lines(
        "Empire Resources:",
        fragment("Resource visibility/scan completeness unknown; partial observations follow.", visibility_known is not True),
        section("\nStrategic Stockpiles:", stockpiles, stockpile_row, when=bool(stockpiles)),
        section("\nLuxury Resources:", sorted(luxuries.items()), lambda kv: f"  {kv[0]}: {kv[1]}{_w(kv[1] > 1, f' ({kv[1] - 1} surplus)')}", when=bool(luxuries)),
        fragment("Surplus counts extra copies only. Check trade options for each partner.", any(n > 1 for n in luxuries.values())),
        section(None, sections, lambda spec: section(f"\n{spec[1]}:", [r for r in owned if r.resource_class == spec[0]], lambda r: f"  {r.name} at ({r.x},{r.y}) — {resource_plot_description(r)}", when=any(r.resource_class == spec[0] for r in owned))),
        section("\nNearby Resource Observations (ownership shown separately):", nearby, lambda r: f"  [{cls_prefix.get(r.resource_class, '?')}] {r.name} at ({r.x},{r.y}) — {r.distance} tiles from {r.nearest_city}; {resource_plot_description(r)}", when=bool(nearby)),
        "Facility presence/pillage does not confirm resource supply or yields. Purchase/development eligibility unchecked; fogged foreign plot details stay unknown.",
    )


def narrate_diplomacy(civs: list[lq.CivInfo]) -> str:
    if not civs:
        return "No known civilizations."

    def civ_block(c: lq.CivInfo):
        if not c.has_met:
            return f"  {c.civ_name} ({c.leader_name}) — not met"
        alliance = f" ({c.alliance_type} alliance{f' Lv{c.alliance_level}' if c.alliance_level > 0 else ''})" if c.alliance_type else ""
        header = f"  {c.civ_name} ({c.leader_name}) — {c.diplomatic_state} ({c.relationship_score:+d}){_w(c.is_at_war, ' **AT WAR**')}{alliance} [player {c.player_id}]"
        cities_line = None
        if c.num_cities > 0:
            if c.visible_cities:
                parts = [f"{vc.name} pop {vc.population} ({vc.x},{vc.y}){_w(vc.has_walls, ' [walls]')}{_w(vc.loyalty_per_turn < -0.5 or vc.loyalty < 50, f' !! loy {vc.loyalty:.0f} ({vc.loyalty_per_turn:+.1f}/t)')}" for vc in c.visible_cities]
                hidden = c.num_cities - len(c.visible_cities)
                cities_line = f"    Cities ({c.num_cities}): {'; '.join(parts)}{_w(hidden > 0, f' + {hidden} in fog')}"
            else:
                cities_line = f"    Cities: {c.num_cities} (all in fog)"
        mil_line = None
        if c.military_strength > 0:
            our = getattr(c, "_our_military", 0)
            if our > 0:
                ratio = c.military_strength / our
                flag = " !! MILITARY THREAT" if ratio >= 1.5 and c.diplomatic_state in ("UNFRIENDLY", "DENOUNCED", "WAR") else _w(ratio >= 2.0, " !! MUCH STRONGER")
                mil_line = f"    Military: {c.military_strength} vs our {our}{_w(ratio >= 1.2 or ratio <= 0.8, f' ({ratio:.1f}x)')}{flag}"
            else:
                mil_line = f"    Military: {c.military_strength}"
        access = [lbl for ok, lbl in ((c.has_delegation, "we have delegation"), (c.they_have_delegation, "they have delegation"), (c.has_embassy, "we have embassy"), (c.they_have_embassy, "they have embassy")) if ok]
        balance = ("ours against them" if c.grievances > 0 else "theirs against us")
        pacts = [next((f"{ci.civ_name} (player {pid})" for ci in civs if ci.player_id == pid), f"player {pid}") for pid in (c.defensive_pacts or [])]
        if c.defensive_pact_with_us:
            pacts.insert(0, "us")
        return [
            header, _identity_line(c.civilization_type, c.leader_type, "    "), cities_line, mil_line,
            f"    Diplomatic visibility: {c.access_level}",
            fragment(f"    Grievances ({balance}): {abs(c.grievances)}", c.grievances != 0),
            fragment(f"    Access: {', '.join(access)}", bool(access)),
            section(None, c.modifiers or [], lambda m: f"    {m.score:+d} {m.text}"),
            fragment(f"    !! DEFENSIVE PACTS with: {', '.join(pacts)}", bool(pacts)),
            section(None, c.agendas or [], lambda a: f"    Agenda: [Hidden] — {a.description}" if a.name == "???" else f"    Agenda: {_w(a.category == 'HIDDEN', '[Hidden] ')}{a.name} — {a.description}"),
            fragment("    Can: " + ", ".join(c.available_actions or []), bool(c.available_actions)),
            fragment("    OPEN_BORDERS proposes a mutual trade.", "OPEN_BORDERS" in (c.available_actions or [])),
        ]

    return render_lines(fragment("GAME OVER", civs[0].game_over), f"{len(civs)} civilizations:", section(None, civs, civ_block))


def narrate_diplomacy_sessions(context: lq.DiplomacyContext) -> str:
    if context.status == "UNKNOWN":
        identities = ", ".join(s.other_civ_name for s in context.sessions)
        return f"Diplomacy context UNKNOWN: {context.reason}. Verified session participants: {identities or 'unavailable'}. Read again before responding; current dialogue and incoming proposal are unverified."
    if context.status == "NONE":
        return "No pending diplomacy sessions."

    def session_block(s: lq.DiplomacySession):
        if s.deal_summary:
            summary = s.deal_summary.replace("They offer:", "Native incoming items from them:").replace("You offer:", "Native incoming items from us:") if context.negotiation_summary and context.negotiation_phase != "ACCEPTABLE" else s.deal_summary
            tail = [f"  Deal: {summary}", f"  Current incoming deal or demand; inspect negotiation eligibility before respond_to_trade(other_player_id={s.other_player_id}, accept=True/False)"]
        elif getattr(s, "choice_status", "UNKNOWN") == "KNOWN":
            tail = [
                f"  Current native choices: {', '.join(k.removeprefix('CHOICE_') for k in s.choice_keys) or 'none'}",
                section(None, s.choices, lambda ch: [
                    f"    {ch.key.removeprefix('CHOICE_')}: {ch.text or 'Meaning UNKNOWN; do not infer an effect from this key.'}",
                    fragment(f"      Native action: {ch.diplomatic_action_type}", bool(ch.diplomatic_action_type)),
                    fragment(f"      Native description: {ch.tooltip}", bool(ch.tooltip)),
                ]),
            ]
        else:
            tail = ["  Current native choices UNKNOWN; no response is authorized by visible text alone."]
        return [
            f"  {s.other_civ_name} ({s.other_leader_name}) — session {s.session_id}, player {s.other_player_id}",
            fragment(f'  Says: "{s.dialogue_text}"', bool(s.dialogue_text)),
            fragment(f"  Reason: {s.reason_text}", bool(s.reason_text)),
            fragment(f"  Buttons: {s.buttons}", bool(s.buttons)), tail,
        ]

    return render_lines(f"Diplomacy context {context.status}: {len(context.sessions)} pending session(s):", fragment(context.negotiation_summary or "", bool(context.negotiation_summary)), section(None, context.sessions, session_block))


def narrate_tech_civics(tc: lq.TechCivicStatus) -> str:
    completed = _w(tc.completed_tech_count > 0 or tc.completed_civic_count > 0, f" | Completed: {tc.completed_tech_count} techs, {tc.completed_civic_count} civics")
    if tc.game_over:
        progress = f" ({tc.current_civic_progress_pct}%)" if tc.current_civic_progress_pct is not None else ""
        return f"GAME OVER{completed}\nFinal research: {tc.current_research}\nFinal civic: {tc.current_civic}{progress}"
    research = f"Researching: {tc.current_research} ({research_turns(tc.current_research_turns)}){completed}" if tc.current_research != "None" else f"No technology being researched!{completed}"
    civic_line = "No civic being progressed!" if tc.current_civic == "None" else f"Civic: {tc.current_civic} ({f'{tc.current_civic_progress_pct}%, ' if tc.current_civic_progress_pct is not None else _w(tc.current_civic_turns_source is not None, 'progress unknown, ')}{research_turns(tc.current_civic_turns, tc.current_civic_turns_source)})"
    techs = sorted(tc.available_techs or [], key=lambda o: o.turns if o.turns >= 0 else float("inf"))
    civics = sorted(tc.available_civics or [], key=lambda o: o.turns if o.turns is not None and o.turns >= 0 else float("inf"))
    era_rank = {e: i for i, e in enumerate(("ERA_ANCIENT", "ERA_CLASSICAL", "ERA_MEDIEVAL", "ERA_RENAISSANCE", "ERA_INDUSTRIAL", "ERA_MODERN", "ERA_ATOMIC", "ERA_INFORMATION", "ERA_FUTURE"))}

    def locked(heading: str, opts, attr: str):
        if not opts:
            return None
        by_era: dict[str, list[str]] = {}
        for o in opts:
            by_era.setdefault(o.era or "UNKNOWN", []).append(f"  {o.name} ({getattr(o, attr)}) — needs: {', '.join(o.missing_prereqs)}{boost_suffix(o)}")
        return [heading, section(None, sorted(by_era, key=lambda e: era_rank.get(e, 99)), lambda e: [f"  -- {e.replace('ERA_', '')} --", by_era[e]])]

    return render_lines(
        research, civic_line,
        section("\nAvailable techs:", techs, research_option_row, when=bool(techs)),
        section("\nAvailable civics:", civics, lambda o: research_option_row(o, civic=True), when=bool(civics)),
        locked("\nLocked techs (prerequisites missing):", tc.locked_techs, "tech_type"),
        locked("\nLocked civics (prerequisites missing):", tc.locked_civics, "civic_type"),
    )


def narrate_pending_deals(context: lq.DiplomacyContext) -> str:
    if context.outgoing_summary:
        if context.outgoing_summary.startswith("EVALUATION_REJECTED|"):
            return context.outgoing_summary + "\nExit this rejected evaluation with trade respond PLAYER_ID --reject --dry-run."
        return context.outgoing_summary + "\nReview this counteroffer, then use trade respond PLAYER_ID --accept --fingerprint FINGERPRINT --dry-run, or trade respond PLAYER_ID --reject --dry-run."
    early = {
        "UNKNOWN": f"Incoming proposal context UNKNOWN: {context.reason}. Run diplomacy pending before responding.",
        "DIALOGUE": "Diplomacy context DIALOGUE: the current encounter is a dialogue. Run diplomacy pending.",
        "NONE": "No pending trade deals (NONE: no open diplomacy session).",
    }.get(context.status)
    if early:
        return early
    shifted = bool(context.negotiation_summary and context.negotiation_phase != "ACCEPTABLE")
    item_row = lambda i, sym, amt: f"    {sym} {i.name}{_w(amt and (i.amount > 1 or i.item_type == 'GOLD'), f' x{i.amount}')}{_w(i.duration > 0, f' for {i.duration} turns')}"

    def deal_block(d: lq.PendingDeal):
        mutual, theirs, ours = [], [], list(d.items_from_us)
        for item in d.items_from_them:
            if item.item_type == "AGREEMENT":
                match = next((other for other in ours if other.item_type == "AGREEMENT"
                              and (other.name, other.amount, other.duration) == (item.name, item.amount, item.duration)), None)
                if match is not None:
                    mutual.append(item)
                    ours.remove(match)
                    continue
            theirs.append(item)
        return [
            f"\n  From: {d.other_player_name} ({d.other_leader_name}) [player {d.other_player_id}]",
            section("  Mutual:", mutual, lambda i: item_row(i, "=", True), when=bool(mutual)),
            section("  Native incoming items from them:" if shifted else "  They offer:", theirs, lambda i: item_row(i, "+", True), when=bool(theirs)),
            section("  Native incoming items from us:" if shifted else "  They want:", ours, lambda i: item_row(i, "-", True), when=bool(ours)),
            f"  -> Inspect native negotiation eligibility before respond_to_trade(other_player_id={d.other_player_id}, accept=True/False)",
        ]

    return render_lines(f"Current INCOMING deal or demand: {len(context.deals)} proposal(s):", fragment(context.negotiation_summary or "", bool(context.negotiation_summary)), section(None, context.deals, deal_block))


def narrate_deal_options(opts: lq.DealOptions) -> str:
    def res_sec(side, lux, strat, known):
        terms = opts.resource_terms.get("OURS" if side == "Our" else "THEIRS", [])
        def quote(name, code, duration):
            length = "duration unknown" if duration is None else (f"{duration} turns" if duration else "one-time")
            return f"{name}={code} ({length})"
        title = f"{side} tradeable resources" if known else f"{side} resource eligibility unknown"
        return [f"\n{title}:", fragment(f"  Luxuries: {', '.join(lux)}", bool(lux)),
                fragment(f"  Strategics: {', '.join(strat)}", bool(strat)),
                fragment("  Terms: " + ", ".join(quote(*term) for term in terms), bool(terms) and known),
                fragment("  None currently offered.", known and not (lux or strat))]
    def city_sec(side, cities, known):
        if not known:
            return f"\n{side} city eligibility unknown"
        return [f"\n{side} eligible cities ({len(cities)}):",
                *(f"  {c.name} (id={c.city_id}, pop {number(c.population)})" for c in cities)]
    alliance = match(
        (bool(opts.current_alliance), lambda: f"  Alliance: {opts.current_alliance} (active)"),
        (opts.alliance_eligible, "  Alliance: at least one native type is eligible; form_alliance checks the selected type"),
        default="  Alliance: no currently verified eligible native type",
    )
    rights = {True: "active", False: "not active", None: "unknown"}
    borders = [f"  Open borders from {opts.other_civ_name}: {rights[opts.has_open_borders]}",
               f"  Open borders granted to {opts.other_civ_name}: {rights[opts.grants_open_borders]}"]
    economy = [
        f"Trade options with {opts.other_civ_name} (player {opts.other_player_id}):",
        fragment("AT WAR — ordinary trade unavailable. Economy only.", opts.is_at_war), "\nEconomy:",
        f"  Our gold: {number(opts.our_gold)} ({'+' if opts.our_gpt >= 0 else ''}{number(opts.our_gpt)}/turn) | Favor: {number(opts.our_favor)}",
        f"  Their gold: {number(opts.their_gold)} ({'+' if opts.their_gpt >= 0 else ''}{number(opts.their_gpt)}/turn) | Favor: {number(opts.their_favor)}",
    ]
    if opts.game_over:
        return render_lines("GAME OVER", economy, fragment(alliance, bool(opts.current_alliance)), borders)
    if opts.is_at_war:
        return render_lines(economy)
    def contracts(rows):
        if rows is None:
            return "Resource contracts unknown"
        for_direction = {"import": "Import from", "export": "Export to"}
        return [f"  {for_direction[r['direction']]} player {r['partner_id']}: {r['resource']} x{r['amount']}"
                f" (from T{r['enacted_turn']}, {r['remaining_turns']} turns left)" for r in rows]

    def payment_limits(side, label):
        def cap(value):
            return "unavailable" if value is False else number(value)
        cash, gpt, favor = map(cap, opts.currency_limits.get(side, (None, None, None)))
        return f"  {label} offer limits: gold {cash}, gold/turn (30 turns) {gpt}, favor {favor}"

    return render_lines(
        economy,
        _installments(opts.gold_installments) if opts.gold_installments != [] else "  No active gold installments with this player.",
        contracts(opts.resource_contracts),
        payment_limits("OURS", "Our"), payment_limits("THEIRS", "Their"),
        res_sec("Our", opts.our_luxuries, opts.our_strategics, opts.our_resource_offers_known),
        res_sec("Their", opts.their_luxuries, opts.their_strategics, opts.their_resource_offers_known),
        fragment("For multiple units use RESOURCE_NAME:amount. A bare name means one unit.",
                 bool(opts.our_strategics or opts.their_strategics or opts.our_luxuries or opts.their_luxuries)),
        "\nCaptured spies (use --offer-captive or --request-captive with the name index and --mode test or send):" if opts.our_captive_offers or opts.their_captive_offers else "\nCaptured spies (read only):",
        "  Our captive eligibility unknown" if opts.our_captive_offers is None else "  We can return: " + (", ".join(opts.our_captive_offers) or "none"),
        "  Their captive eligibility unknown" if opts.their_captive_offers is None else "  They can return: " + (", ".join(opts.their_captive_offers) or "none"),
        city_sec("Our", opts.our_cities, opts.our_city_offers_known),
        city_sec("Their", opts.their_cities, opts.their_city_offers_known),
        "\nAgreements:", borders, alliance,
    )


def _describe_trade_item(item: lq.TestTradeItem) -> str:
    if item.item_type == "CAPTIVE":
        return f"Captive spy (name index {item.value_id})"
    if item.item_type == "GOLD":
        return f"{item.amount} gold/turn ({item.duration} turns)" if item.duration > 0 else f"{item.amount} gold"
    if item.item_type == "RESOURCE":
        name = f"Resource (id={item.value_id})" if item.value_id.lstrip("-").isdigit() else _label(item.value_id, "RESOURCE_")
        return f"{name}{_w(item.amount > 1, f' x{item.amount}')}{_w(item.duration > 0, f' ({item.duration} turns)')}"
    if item.item_type == "AGREEMENT":
        return f"Agreement (subtype={item.subtype_id}, value={item.value_id}, duration={item.duration} turns)" if item.subtype_id.lstrip("-").isdigit() else f"{_label(item.subtype_id, 'DIPLOACTION_')} (duration={item.duration} turns)"
    return {"FAVOR": f"{item.amount} diplomatic favor", "CITY": f"City (id={item.value_id})", "GREAT_WORK": f"Great Work (id={item.value_id or 'UNKNOWN'})"}.get(item.item_type, f"{item.item_type} ({item.amount})")


def narrate_test_trade(result: lq.TestTradeResult, *, same_terms: bool, preview: bool, action: str = "") -> str:
    # Native replies contain only the returned items. Compare full fingerprints upstream.
    def offer(label, side):
        items = [_describe_trade_item(i) for i in result.counter if i.side == side]
        return fragment(f"  {label}: {', '.join(items)}", bool(items))

    response = (
        "EQUALIZE_FAILED | Preview could not balance the offer. Acceptance unknown." if preview and action == "EQUALIZE_FAILED"
        else "AI response: REJECTED — these terms were not accepted" if result.rejected
        else "AI response: no comparable terms returned. Acceptance unknown." if not result.counter
        else "TERMS_MATCH | Preview returned unchanged terms. A formal evaluation may still reject them." if preview and same_terms
        else "AI response: terms match the offer" if same_terms
        else "AI counter-offer (what they consider fair):"
    )
    return render_lines(
        f"{'Trade test' if preview else 'Native trade response'} with {result.other_civ_name} (player {result.other_player_id}):",
        response, offer("We give", "US"), offer("They give", "THEM"),
    )


def narrate_policies(gov: lq.GovernmentStatus) -> str:
    final = gov.change_reason == "GAME_OVER"
    cost = match(
        (gov.policy_unlock_cost == 0 and gov.can_change_now is not True, "Policy unlock cost: 0 (change window not confirmed open)"),
        (gov.policy_unlock_cost == 0, "Policy change cost: free"),
        (gov.policy_unlock_cost is None, "Policy change cost: unknown"),
        default=lambda: f"Policy change cost: {number(gov.policy_unlock_cost)} {gov.policy_unlock_currency or 'unknown currency'}; balance: {number(gov.policy_unlock_balance)}",
    )
    return render_lines(
        f"Government: {gov.government_name} ({gov.government_type})", "GAME OVER" if final else cost,
        None if final else f"Changed plan allowed by general checks: {yes_no_unknown(gov.can_change_now)}; {gov.change_reason}. Complete slot plan still requires native validation.",
        fragment(f"Candidate coverage: {gov.coverage}; excludes obsolete/no-add-slot cards by default. Inspect one with policy show --policy POLICY_ID.", bool(gov.coverage) and not final),
        section(f"\n{len(gov.slots)} policy slots:", gov.slots, lambda s: f"  Slot {s.slot_index} ({s.slot_type.replace('SLOT_', '').title()}): {f'{s.current_policy_name} ({s.current_policy})' if s.current_policy else 'EMPTY'}", when=bool(gov.slots)),
        fragment("\nPolicy candidates (current change restrictions apply):", bool(gov.available_policies)),
        section(None, dict.fromkeys(p.slot_type for p in gov.available_policies or []), lambda st: section(
            f"  {st.replace('SLOT_', '').replace('_', ' ').title()}:", [p for p in (gov.available_policies or []) if p.slot_type == st],
            lambda p: f"    {p.name} ({p.policy_type}): {p.description} [can add now {yes_no_unknown(p.can_use_now)}; {p.reason}]",
        )),
        fragment("Incomplete policy layout. Slotted card effects unverified until all slots are filled.",
                 not final and any(not s.current_policy for s in gov.slots)),
        fragment("\nUse set_policies with SLOT=POLICY_ID pairs from the current list. Fill every empty slot in one plan.",
                 not final and bool(gov.slots) and gov.can_change_now is True and any(p.can_use_now is True for p in gov.available_policies)),
        None if final else "Wildcard slots can accept any policy type.",
    )


def narrate_governors(gov: lq.GovernorStatus) -> str:
    def assignment(governor):
        if governor.neutralized_turns is not None and governor.neutralized_turns > 0:
            return f"Neutralized ({governor.neutralized_turns} {'turn' if governor.neutralized_turns == 1 else 'turns'} remaining)"
        if governor.cannot_assign is True:
            return "City assignment unavailable under current rules"
        state = "Unassigned"
        if governor.assigned_city_id >= 0:
            progress = "establishment unknown"
            if governor.is_established is not None:
                turns = governor.turns_to_establish
                progress = "established" if governor.is_established else f"{number(turns)} {'turn' if turns == 1 else 'turns'} to establish"
            owner = governor.assigned_city_owner if governor.assigned_city_owner is not None else "unknown"
            state = f"{governor.assigned_city_name} ({progress}) [owner:{owner}, city:{governor.assigned_city_id}]"
        return state if governor.neutralized_turns is not None else state + " (neutralization unknown)"

    can_promote = not gov.game_over and gov.points_available > 0 and any(
        promotion.can_earn is True for governor in gov.appointed for promotion in governor.available_promotions
    )
    return render_lines(
        f"Governor Points: {gov.points_available} available, {gov.points_spent} spent",
        "GAME OVER" if gov.game_over else f"Native-ineligible choices omitted: {gov.omitted_promotions} promotions, {gov.omitted_appointments} appointments. Full current tree: governor list --include-ineligible.",
        fragment("** Can appoint a new governor! ** Use appoint_governor(governor_type).", gov.can_appoint and not gov.game_over),
        fragment("Can promote an appointed governor. Use promote_governor(governor_type, promotion_type).", can_promote),
        section(f"\nAppointed ({len(gov.appointed)}):", gov.appointed, lambda g: [
            f"  {g.name} ({g.governor_type}) — {assignment(g)}",
            section("    Acquired promotions:", g.acquired_promotions,
                    lambda p: f"      {p.name} ({p.promotion_type}): {p.description}", when=bool(g.acquired_promotions)),
            fragment("    Unacquired promotions with native eligibility:", bool(g.available_promotions)),
            section(None, g.available_promotions or [], lambda p: f"      {p.name} ({p.promotion_type}): {p.description}; native can earn {yes_no_unknown(p.can_earn)}"),
        ], when=bool(gov.appointed)),
        section(f"\nUnappointed candidates ({len(gov.available_to_appoint)}):", gov.available_to_appoint, lambda g: [
            f"  {g.name} — {g.title} ({g.governor_type}); native can appoint {yes_no_unknown(g.can_appoint)}",
            fragment(f"    {g.description}", bool(g.description)),
            fragment(f"    Base: {g.base_ability} — {g.base_ability_desc}", bool(g.base_ability)),
            section(None, sorted(g.promotions or [], key=lambda p: (p.level, p.column)), lambda p: f"    L{p.level}: {p.name} ({p.promotion_type}) — {p.description}"),
        ], when=bool(gov.available_to_appoint)),
        fragment("\nFor a new assignment, use assign_governor(governor_type, city_id, target_owner).",
                 not gov.game_over and any(g.cannot_assign is not True and not g.neutralized_turns for g in gov.appointed)),
        None if gov.game_over else "If an idle reminder still blocks the turn after review, governor review acknowledges it without assigning or spending titles.",
        fragment(f"For a governor opportunity, governor review --keep-titles {gov.points_available} retains the available titles.",
                 not gov.game_over and gov.points_available > 0),
    )


def narrate_unit_promotions(status: lq.UnitPromotionStatus) -> str:
    if status.status == "unknown":
        return f"Promotion observation unknown (requested unit id:{status.unit_id}): {status.error or 'native facts unavailable'}."
    flag, identity = yes_no_unknown, status.identity or {}
    val = lambda v: "unknown" if v is None else v
    abilities = status.nihang_strength_abilities
    strength = "unknown" if abilities is None else ", ".join(abilities) or "none"
    idx_str = lambda vals: "unknown" if vals is None else (",".join(map(str, vals)) if vals else "none (known empty)")
    return render_lines(
        f"Native promotions for {status.unit_type} (id:{status.unit_id}, owner:{identity.get('player_id', 'unknown')}, turn:{identity.get('turn', 'unknown')}):",
        f"  UI check: {flag(status.can_offer_promotions)}; execute command now: {flag(status.can_promote_now)}; core busy: {flag(status.core_busy)}.",
        f"  UI candidate indices: {idx_str(status.ui_candidates)}.",
        f"  Current candidate indices: {idx_str(status.current_candidates)}.",
        f"  References: moves:{val(status.moves)}; XP:{val(status.xp)}/{val(status.xp_needed)}; owned promotions:{val(status.promotion_count)}.",
        fragment(f"  Nihang strength abilities: {strength}.", status.unit_type == "UNIT_LAHORE_NIHANG"),
        fragment(f"  Acquired: {', '.join(status.owned_promotions or [])}.", bool(status.owned_promotions)),
        section(None, status.promotions or [], lambda p: f"  {p.name or p.promotion_type} ({p.promotion_type}, index:{p.index}): UI candidate:{flag(p.ui_candidate)}, current candidate:{flag(p.current_candidate)}, owned:{flag(p.has_promotion)}, selectable now:{flag(p.can_select_now)}; {p.description or 'description unknown'}"),
        fragment(f"  Unknown fields: {', '.join(status.unknown_fields or [])}.", bool(status.unknown_fields)),
        "InGame native UI/current checks; Runtime pending gates still apply. MP/XP do not establish a refusal reason. Execution rechecks current native qualification.",
    )


def narrate_city_states(status: lq.EnvoyStatus) -> str:
    cs_list = status.city_states or []
    def rivals(cs):
        if cs.known_rival_envoys is None:
            return " [rival envoy counts unknown]"
        counts = ", ".join(f"player {pid}={n}" for pid, n in cs.known_rival_envoys.items())
        return f" [known rivals, effective envoys: {counts}]" if counts else ""

    return render_lines(
        (f"GAME OVER — Unspent envoy tokens: {status.tokens_available}" if status.game_over
         else f"Envoy tokens available: {status.tokens_available}"),
        fragment("No known city-states.", not cs_list),
        section(f"\n{len(cs_list)} known city-states:", cs_list, lambda cs: (
            f"  {cs.name} ({cs.city_state_type}) — {cs.effective_envoys} effective envoys"
            f"{' [AT WAR]' if cs.is_at_war is True else ' [at peace]' if cs.is_at_war is False else ' [war status unknown]'}"
            f" (Suzerain: {cs.suzerain_name}){_w(cs.can_send_envoy and status.tokens_available > 0, ' [can send]')}"
            f"{_w(cs.can_send_envoy is None, ' [envoy eligibility unknown]')}"
            f" [player {cs.player_id}] [capital city id:{cs.capital_city_id if cs.capital_city_id is not None else 'unknown'}]"
            f"{rivals(cs)}"
        ), when=bool(cs_list)),
        fragment(f"Envoy review pending. city-state keep {status.tokens_available} retains all unspent tokens.",
                 not status.game_over and status.tokens_available > 0 and status.can_keep_envoys is True),
        fragment("Envoy review eligibility unknown.", status.tokens_available > 0 and status.can_keep_envoys is None and not status.game_over),
        fragment("Envoy review unavailable now.", status.tokens_available > 0 and status.can_keep_envoys is False and not status.game_over),
        fragment("\nUse send_envoy(player_id) to send an envoy.", not status.game_over and status.tokens_available > 0 and any(cs.can_send_envoy for cs in cs_list)),
    )


def narrate_pantheon_status(status: lq.PantheonStatus) -> str:
    if status.has_pantheon:
        return render_lines(f"Pantheon: {status.current_belief_name} ({status.current_belief})", f"Faith: {number(status.faith_balance)}")
    avail = status.available_beliefs or []
    return render_lines(
        f"No pantheon selected. Faith: {number(status.faith_balance)}",
        section(f"\n{len(avail)} available beliefs:", avail, belief_row, when=bool(avail)),
        fragment("\nUse choose_pantheon(belief_type) to found a pantheon.", bool(avail)),
        fragment("No beliefs available (all taken or insufficient faith).", not avail),
    )


def narrate_religion_founding_status(status: lq.ReligionFoundingStatus) -> str:
    if status.has_religion:
        slots = status.unspent_slots
        return render_lines(
            f"Religion: {status.religion_name} ({status.religion_type})", f"Faith: {number(status.faith_balance)}",
            f"Unspent belief slots: {slots if slots is not None else 'unknown'}",
            section(None, status.beliefs_by_class.items(), lambda g: section(
                f"\n{g[0].replace('BELIEF_CLASS_', '').title()} beliefs ({len(g[1])}):", g[1], belief_row), when=bool(slots)),
            fragment("Use religion add-belief BELIEF_TYPE to fill one slot.", bool(slots and status.beliefs_by_class)),
        )
    rels = status.available_religions or []
    return render_lines(
        f"No religion founded. Faith: {number(status.faith_balance)}",
        f"Pantheon: index {status.pantheon_index}" if status.pantheon_index >= 0 else "No pantheon selected.",
        f"Earned belief slots: {number(status.beliefs_earned)}",
        fragment(f"Founding unit held: {yes_no_unknown(status.has_founding_unit)}", status.beliefs_earned == 0),
        section(f"\nAvailable religions ({len(rels)}):", rels, lambda r: (
            f"  {r[1]} ({r[0]})" + (" requires --custom-name" if r[0] in status.custom_name_required else "")
        ), when=bool(rels)),
        section(None, status.beliefs_by_class.items(), lambda g: section(f"\n{g[0].replace('BELIEF_CLASS_', '').title()} beliefs ({len(g[1])}):", g[1], belief_row)),
        fragment("\nUse found_religion(religion_type, follower_belief, founder_belief) after confirmed Great Prophet activation on a Holy Site or Stonehenge. For founder_belief choose a Founder, Enhancer or Worship belief.", bool(rels and status.beliefs_by_class)),
    )


def narrate_dedications(status: lq.DedicationStatus) -> str:
    eras = ("Ancient", "Classical", "Medieval", "Renaissance", "Industrial", "Modern", "Atomic", "Information")
    era = status.era_name or (f"{eras[status.era]} Era" if 0 <= status.era < len(eras) else f"Era {status.era}")
    choosing = status.selections_allowed > 0
    return render_lines(
        f"{status.age_type} Age — {era}",
        f"Era score: {status.era_score} | Next-era thresholds (Dark: {status.dark_threshold}, Golden: {status.golden_threshold})",
        fragment(f"\nActive dedications: {', '.join(status.active or [])}", bool(status.active)),
        section(f"\n{status.selections_allowed} dedication(s) to choose:", status.choices, lambda c: f"  [{c.index}] {c.name}: {c.golden_desc if status.age_type in ('Golden', 'Heroic') else c.dark_desc if status.age_type == 'Dark' else c.normal_desc}", when=choosing),
        fragment("\nUse choose_dedication(dedication_index=N) to select.", choosing),
        fragment("\nNo dedications available or required.", not choosing and not status.active),
    )


def _placement_warnings(p):
    def warning(value, kind, verb):
        if value == "none":
            return None
        if value == "unknown":
            return f"⚠ {kind} unknown"
        return f"⚠ {verb} {_label(value, kind.upper() + '_', case='lower')}"
    return fields(warning(p.improvement, "improvement", "REMOVES"),
                  warning(p.resource, "resource", "DISPLACES"), sep=", ")


def narrate_district_advisor(placements: list[lq.DistrictPlacement], district_type: str) -> str:
    if len(placements) == 1 and placements[0].active:
        p = placements[0]
        return f"Work on {district_type} is already underway at ({p.x},{p.y})."
    if len(placements) == 1 and placements[0].repair:
        p = placements[0]
        return f"Repair {district_type} at ({p.x},{p.y}) with --x {p.x} --y {p.y}."
    if len(placements) == 1 and placements[0].resume:
        p = placements[0]
        return f"Resume {district_type} at its existing unfinished site ({p.x},{p.y}) with --x {p.x} --y {p.y}."

    def row(ip):
        i, p = ip
        yields = ", ".join(f"{k} unknown" if v is None else f"{v:g} {k}" for k, v in p.adjacency.items())
        detail = fields(p.terrain_desc, _placement_warnings(p) or None, sep=" — ")
        return (f"  #{i} ({p.x},{p.y}) Native plot adjacency: {_victory_number(p.total_adjacency)} "
                f"({yields or 'no adjacency'}) — {detail}")

    return list_report(
        placements, f"No valid placement tiles for {district_type}.", f"{district_type} placement options ({len(placements)} native available tiles; unranked):",
        row, indexed=True,
    )


def narrate_wonder_advisor(placements: list[lq.WonderPlacement] | lq.PlacedWonder, wonder_name: str) -> str:
    if isinstance(placements, lq.PlacedWonder):
        if placements.active:
            return f"{wonder_name} is already in production at its existing site."
        return f"Resume {wonder_name} at its existing site without coordinates."
    def row(ip):
        i, p = ip
        tags = fields(fragment("river", p.has_river), fragment("coastal", p.is_coastal), sep=", ")
        warns = _placement_warnings(p)
        return f"{'!!' if warns else '  '} #{i} ({p.x},{p.y}) {_label(p.terrain, 'TERRAIN_', case='lower')}{_w(p.feature != 'none', ' ' + _label(p.feature, 'FEATURE_', case='lower'))}{_w(tags, f' [{tags}]')}{_w(warns, f' — {warns}')}"

    return list_report(placements, f"No valid placement tiles for {wonder_name} in this city.", f"{wonder_name} placement options ({len(placements)} native available tiles; unranked):", row, indexed=True)


def narrate_purchasable_tiles(tiles: list[lq.PurchasableTile]) -> str:
    return list_report(
        tiles, "No purchasable tiles.", f"{len(tiles)} native tile purchase candidates (unranked):",
        lambda t: f"  ({t.x},{t.y}): gold {number(t.cost)}; balance {number(t.balance)}; can buy {yes_no_unknown(t.can_purchase)}; {t.reason}{_shortfall(t.cost, t.balance, '; short')} — {t.terrain}{_w(t.resource, f' [{t.resource}{_RES_MARKERS.get(t.resource_class or str(), str())}]')}",
    )


def narrate_great_people(gp: list[lq.GreatPersonInfo], *, report=None) -> str:
    header = []
    if report is not None:
        filters = [f"{k}={v}" for k, v in (("individual_id", report.individual_id), ("class_type", report.class_type)) if v is not None]
        header = [
            f"Current Great People timeline: native total {number(report.native_total)}; matched {number(report.matched)}; shown {len(gp)}; scan complete {'yes' if report.scan_complete else 'unknown'}.",
            fragment(f"Filter: {', '.join(filters)} (AND; current timeline only).", bool(filters)),
            fragment(f"Exhausted native classes ({report.exhausted_count}): {', '.join(report.exhausted_classes or [])}. No current individual in these classes.", bool(report.exhausted_classes)),
            fragment(f"Incomplete observation: {', '.join(report.errors or [])}", bool(report.errors)),
        ]
    if not gp:
        if report is None:
            return "No Great People in timeline."
        return render_lines(header, match(
            (report.scan_complete and (report.individual_id is not None or report.class_type is not None), "No current timeline candidate matches this filter."),
            (report.scan_complete and bool(report.exhausted_count), "No current timeline candidates; all observed classes are exhausted."),
            (report.scan_complete, "Current timeline is empty."),
            default="Candidate absence is unknown; no complete timeline result established.",
        ))
    shared = {
        lbl: vals[0] for lbl, attr in (("gold", "gold_balance"), ("faith", "faith_balance"))
        if len(gp) > 1 and (vals := [getattr(p, attr) for p in gp])[0] is not None and all(v == vals[0] for v in vals)
    }

    def quote(lbl: str, cost, bal, eligible) -> str:
        reason = _shortfall(cost, bal, "; INSUFFICIENT_RESOURCE, short") or _w(eligible is False, "; NATIVE_INELIGIBLE (native API gives no detailed reason)") or _w(cost is None or eligible is None or bal is None, "; OBSERVATION_UNAVAILABLE")
        return f"{lbl} {number(cost)}{_w(lbl not in shared, f'; balance {number(bal)}')}; can patronize {yes_no_unknown(eligible)}{reason}"

    return render_lines(
        header, f"{len(gp)} Great People:",
        fragment(f"Shared balances in this response: {'; '.join(f'{k} {number(v)}' for k, v in shared.items())}.", bool(shared)),
        section(None, gp, lambda g: [
            f"  {g.class_name}: {g.individual_name} ({g.era_name}) — {g.claimant} — your points: {number(g.player_points)}/{number(g.cost)}{_w(g.can_recruit, ' [CAN RECRUIT]')}",
            fragment(f"    Ability: {g.ability}", bool(g.ability)),
            f"    Patronage quote: {quote('gold', g.gold_cost, g.gold_balance, g.can_patronize_gold)} / {quote('faith', g.faith_cost, g.faith_balance, g.can_patronize_faith)}",
            fragment("    Recruitment eligibility: unknown", g.can_recruit is None),
            f"    (individual_id: {g.individual_id}{_w(g.class_type is not None, f'; class_type: {g.class_type}')})",
        ]),
    )


def narrate_gp_advisor(result: lq.GPAdvisorResult) -> str:
    artist = result.gp_class == "GREAT_PERSON_CLASS_ARTIST"
    artistic = result.gp_class in {"GREAT_PERSON_CLASS_WRITER", "GREAT_PERSON_CLASS_ARTIST", "GREAT_PERSON_CLASS_MUSICIAN"}
    charges = "charges unknown" if result.charges < 0 else f"{result.charges} charge(s)"
    remaining = f":{result.writer_remaining} (native preview)" if result.writer_remaining is not None else " unknown"
    charge_note = (f" [action charges:{result.charges if result.charges >= 0 else 'unknown'}; remaining creations{remaining}]"
                   if artistic or result.general and result.general.creates_work else f" [{charges}]")
    if result.gp_class == "GREAT_PERSON_CLASS_COMANDANTE_GENERAL":
        return render_lines(
            f"Comandante General {result.gp_name} at ({result.gp_x},{result.gp_y}){charge_note}",
            f"Can retire here now: {yes_no_unknown(result.can_retire)}",
            f"Retirement effect: {result.retirement_effect or 'unknown'}",
            f"Passive effect: {result.passive_effect or 'unknown'}",
            "Retirement consumes this individual. Nearby Llaneros can heal when the Comandante retires.",
        )
    slot_label = {
        "GREAT_PERSON_CLASS_WRITER": "writing-compatible great work slots",
        "GREAT_PERSON_CLASS_MUSICIAN": "music-compatible great work slots",
        "GREAT_PERSON_CLASS_ARTIST": "art-compatible great work slots",
    }.get(result.gp_class, "great work slots")

    def writing_progress():
        works = result.writer_works or {}
        preview = result.writer_preview or ()
        candidate = result.writer_next_candidate
        confirmed = [f"{key} #{proof[0]} T{proof[1]}" for key, proof in works.items() if proof]
        missing = [key for key, proof in works.items() if proof is None and key not in preview]
        count = f"at least {len(confirmed)} created" if confirmed else "created count unknown"
        return render_lines(
            f"Writer {number(result.individual_id)}: {count}, next work {result.writer_next_work or 'unknown'}.",
            fragment("Native command preview: " + ", ".join(preview), candidate is not None),
            fragment(f"Unconfirmed next candidate (first listed): {candidate}", candidate is not None),
            fragment("Verified titles: " + ", ".join(confirmed), bool(confirmed)),
            fragment("Unverified titles: " + ", ".join(missing), bool(missing)),
        )

    def repeat_slots(city):
        if not artist:
            return ""
        count = city.same_artist_slots_free
        return f", free slots in buildings already displaying this artist: {count if count >= 0 else 'unknown'}"

    def plots(points):
        return "unknown" if points is None else ", ".join(f"({x},{y})" for x, y in points) or "none"

    transfers = None if artistic else f"Revealed teleport targets: {plots(result.transfer_plots)}"
    if general := result.general:
        return render_lines(
            f"Great General {result.gp_name} unit:{general.unit_id} at ({result.gp_x},{result.gp_y}){charge_note}",
            f"Individual {number(general.individual_id)} {general.individual_type or 'unknown'}",
            transfers,
            f"Passive aura: {general.passive or 'unknown'}",
            f"Revealed aura area: {plots(general.area)}",
            "Own units in area, observed general abilities (source and stacking unverified):",
            "  " + ("unknown" if general.abilities is None else "none") if not general.abilities else None,
            section(None, general.abilities or [], lambda a:
                    f"  unit:{a[0]} strength {yes_no_unknown(a[1])}, movement {yes_no_unknown(a[2])}"),
            f"Retire here: {yes_no_unknown(general.can_retire)}. Effect: {general.action or 'unknown'}",
            fragment(f"  {general.failure}", bool(general.failure)),
            "Retirement tile highlights disabled" if general.highlights is False else
            f"Revealed retirement highlights: {plots(result.activation_plots)}",
            fragment(f"Required district: {general.required_district}", bool(general.required_district)),
            fragment("City scan: unknown or incomplete.", bool(general.required_district) and result.cities_known is not True),
            section(None, result.cities, lambda city:
                    f"  {city.city_name} ({city.district_x},{city.district_y}) native highlight {yes_no_unknown(city.can_activate)}",
                    when=bool(general.required_district)),
        )
    admiral = []
    if result.gp_class == "GREAT_PERSON_CLASS_ADMIRAL":
        passive = result.admiral_passive
        admiral = [
            f"individual_id: {result.admiral_individual if result.admiral_individual is not None else 'unknown'}",
            f"Passive: {'unknown' if passive is None else passive or 'none'}",
            f"Revealed passive area (ship bonuses unverified): {plots(result.admiral_area)}",
            f"Retire here: {yes_no_unknown(result.admiral_can_retire)}. Retirement rewards require separate evidence.",
        ]
    if result.gp_class == "GREAT_PERSON_CLASS_MERCHANT":
        individual = result.individual_id if result.individual_id is not None else "unknown"
        merchant = (f"Merchant individual_id:{individual} at ({result.gp_x},{result.gp_y}), "
                    f"activate here: {yes_no_unknown(result.can_activate_here)}")
    else:
        merchant = ""
    profile = None
    if result.gp_class in {"GREAT_PERSON_CLASS_SCIENTIST", "GREAT_PERSON_CLASS_ENGINEER",
                           "GREAT_PERSON_CLASS_MERCHANT", "GREAT_PERSON_CLASS_PROPHET"}:
        passive = ("none" if result.has_passive is False else
                   result.passive_effect or ("present, details unknown" if result.has_passive else "unknown"))
        profile = render_lines(
            merchant or f"individual:{number(result.individual_id)} | Native permission to activate here now: {yes_no_unknown(result.can_activate_here)}",
            f"Activation requirements: {result.action_usage or 'unknown'}",
            f"Activation effect (description): {result.action_effect or 'unknown'}",
            f"Passive: {passive}",
        )
    return render_lines(
        f"Activation site for {result.gp_name}: {result.activation_site}{charge_note}" if result.activation_site else
        f"Activation city observations for {result.gp_name} ({_label(result.gp_class, 'GREAT_PERSON_CLASS_')} -> {_label(result.target_district, 'DISTRICT_')}):{charge_note}",
        writing_progress() if result.gp_class == "GREAT_PERSON_CLASS_WRITER" else None,
        fragment(f"Native creation eligibility here ({result.gp_x},{result.gp_y}): {yes_no_unknown(result.can_create_now)}", artistic),
        profile,
        transfers,
        *admiral,
        "Revealed native activation highlights: " + plots(result.activation_plots),
        fragment(("Check native activation eligibility on an owned unfinished wonder tile. Highlights alone do not confirm readiness."
         if result.gp_class == "GREAT_PERSON_CLASS_ENGINEER" and result.target_district == "DISTRICT_WONDER" else
         "City observations use the individual's required district when available, otherwise the class district. Check readiness and effects separately."), not result.activation_site),
        fragment("A city center marks the city location only. Check native highlights for activation sites.",
                 any(city.city_center_reference for city in result.cities)),
        fragment("Great work slots count compatibility with this individual's full collection; they do not measure remaining creations or current activation eligibility.", artistic),
        fragment("For art museum themes, check for different artists and the same art type. Placement and bonuses are unconfirmed.", artist),
        fragment("City scan: unknown or incomplete.", result.cities_known is not True),
        fragment("  No matching city confirmed in this observation.", not result.cities and not result.activation_site),
        section(None, enumerate(result.cities or [], 1), lambda ic: (
            f"  {ic[0]}. {ic[1].city_name}{_w(ic[1].city_center_reference, ' [city center]')} ({ic[1].district_x},{ic[1].district_y}) — native highlight {yes_no_unknown(ic[1].can_activate)}; "
            f"distance {ic[1].distance}, current city yield {number(ic[1].city_yield)}"
            f"{f', {ic[1].slots_free}/{ic[1].slots_total} {slot_label} free' if ic[1].slots_free >= 0 else _w(artistic, ', great work slots unknown')}"
            f"{repeat_slots(ic[1])}"
        )),
    )


def narrate_religion_status(rs: lq.ReligionStatus) -> str:
    if not rs.cities and not rs.summary:
        return "No religion data available."
    by_civ: dict[str, list[lq.CityReligionInfo]] = {}
    for c in rs.cities:
        by_civ.setdefault(c.civ_name, []).append(c)
    return render_lines(
        section("Religious Victory Tracker:", rs.summary, lambda s: f"  {s.religion_name}: majority in {s.civs_with_majority}/{s.total_majors} civilizations{' !! VICTORY ACHIEVED' if s.civs_with_majority >= s.total_majors else _w(s.civs_with_majority >= s.total_majors - 1, ' !! IMMINENT')}", when=bool(rs.summary)),
        fragment("", bool(rs.cities)),
        section(None, by_civ.items(), lambda kv: section(f"{kv[0]}:", kv[1], lambda c: (
            f"  {c.city_name} (pop {c.population}) — {c.majority_religion}"
            + (f" ({', '.join(f'{n}:{k}' for n, k in c.followers.items())})" if c.followers else "")
        ))),
    )


def narrate_trade_routes(status: lq.TradeRouteStatus) -> str:
    def protection(t):
        label = {"mandekalu_land": "Mandekalu land", "bireme_sea": "Bireme sea"}.get(t.plunder_protection)
        return f" [{label} protection at ({t.x},{t.y})]" if label else ""

    on_route = [t for t in status.traders if t.on_route]
    idle = [t for t in status.traders if not t.on_route]
    free = status.capacity - status.occupied_slots if status.occupied_slots is not None else None
    return render_lines(
        fragment("GAME OVER", status.game_over),
        f"Trade Routes: {status.active_count}/{status.capacity} active",
        section(f"\nOn route ({len(on_route)}):", on_route, lambda t: f"  Trader (id:{t.unit_id}) {t.route_origin or '?'} -> {t.route_dest or '?'} ({'Domestic' if t.is_domestic else 'City-State' if t.is_city_state else t.route_owner or '?'}){trade_suffix(t)}{protection(t)}", when=bool(on_route)),
        section(f"\nIdle ({len(idle)}):", idle, lambda t: f"  Trader (id:{t.unit_id}) at ({t.x},{t.y})" + ("" if status.game_over else " — moves available" if t.has_moves else " — no moves left") + protection(t), when=bool(idle)),
        fragment("\nNo trader units.", not status.traders),
        fragment(f"\n{free} free route slot(s).", not status.game_over and free is not None and free > 0),
        fragment(f"\nWARNING: {status.ghost_count} ghost route record(s) in engine (observed route records: {status.active_count + status.ghost_count}, only {status.active_count} have living traders).", status.ghost_count > 0),
    )


def narrate_trade_destinations(dests: list[lq.TradeDestination]) -> str:
    if not dests:
        return "No legal trade route destinations for this ready trader (native checks completed)."
    fmt = lambda d, own=False: f"  {d.city_name}{_w(own and d.owner_name, f' ({d.owner_name})')} at ({d.x},{d.y}){_w(d.repeat_route, ' [Repeat previous route]')}{trade_suffix(d)}"
    dom, foreign, quests = [d for d in dests if d.is_domestic], [d for d in dests if not d.is_domestic], [d.city_name for d in dests if d.has_quest]
    return render_lines(
        f"{len(dests)} trade route destinations:",
        section("\nDomestic (food + production to origin):", dom, fmt, when=bool(dom)),
        section("\nInternational (gold to origin):", foreign, lambda d: fmt(d, True), when=bool(foreign)),
        fragment(f"\nCity-state quests (send trade route for envoy): {', '.join(quests)}", bool(quests)),
        "\nUse unit_action with action='trade_route', target_x=X, target_y=Y",
    )


def narrate_world_congress(status: lq.WorldCongressStatus) -> str:
    subjects = {"target": "individual target", "debit": "favor balance debit", "rule": "final active rule", "effect": "active native modifier", "numeric": "measured numeric change"}
    fact_row = lambda f: (
        f"Native Congress {subjects[f.kind]} {f.stage} {f.key}: {f.status}"
        + (f" ({', '.join(f'{k}=' + ('UNKNOWN' if v is None else str(v)) for k, v in f.data.items())})" if f.data else "")
    )
    vote_review = [
        f"Native vote review {v.stage} {v.kind} {v.key}: {v.status}; "
        + (f"requested votes={v.requested_votes}; " if v.requested_votes is not None else "")
        + f"allocated option={v.expected[0]}, votes={v.expected[1]}; observed {'UNKNOWN' if v.observed is None else f'option={v.observed[0]}, votes={v.observed[1]}'}"
        f"{_w(v.kind == 'resolution' and not any(f.kind == 'target' and f.stage == v.stage and f.key == v.key and f.status != 'UNKNOWN' for f in status.review_facts), '; individual resolution target unverified')}"
        for v in status.vote_review
    ] + [fact_row(f) for f in status.review_facts]
    if status.game_over:
        return render_lines("World Congress: GAME OVER", f"Favor: {status.favor}",
                            f"Native stage: {status.native_stage} | local request: {status.local_request}",
                            vote_review, section(None, status.resolutions, lambda r:
                                f"  {r.name} — recorded outcome: {r.chosen_label or 'UNKNOWN'} {r.chosen_thing or ''}"))
    request_review = []
    if status.local_request in ("CONTINUE_REQUESTED", "FINISHED"):
        request_review = [
            f"World Congress: local request {status.local_request} | native stage: {status.native_stage}",
            "Local request recorded, not a receipt of vote acceptance. Do not repeat votes, submission or continuation.",
            "Check turn status for an outstanding ordinary turn request.",
            fragment(f"Local plan allocation (not acceptance): {status.vote_allocation}", bool(status.vote_allocation)),
        ]
        if status.is_in_session or status.local_request == "CONTINUE_REQUESTED":
            return render_lines(request_review, f"Favor: {status.favor}", vote_review)
    # The native meeting counter can still read zero immediately after review.
    imminent = not status.is_in_session and status.turns_until_next == 0 and status.local_request != "FINISHED"
    if status.is_in_session or imminent:
        elig = {"EMPTY": "EMPTY (no eligible proposals)", "CHOICES": "CHOICES (eligible proposals require explicit votes)"}.get(status.proposal_status, "UNKNOWN (eligibility not verified)")
        costs = ", ".join(f"{i+1}={c}" for i, c in enumerate(status.favor_costs)) if status.vote_cost_status == "KNOWN" else "UNKNOWN"
        status_block = [
            [
                f"World Congress: IN SESSION | native stage: {status.native_stage} | local request: {status.local_request}",
                fragment("Local operations requested, not a receipt of acceptance or meeting completion. Do not repeat votes.", status.local_request in ("VOTES_REQUESTED", "SUBMIT_REQUESTED", "CONTINUE_REQUESTED")),
                fragment("No local tool request recorded; this is not proof votes are absent. Use queue_wc_votes only for new explicit choices; [] requires a verified no-choice stage.", status.native_stage in ("STAGE1", "STAGE2") and status.local_request == "NONE"),
                f"Native proposal eligibility: {elig}; no default proposal votes are supplied.",
            ] if status.is_in_session else ["World Congress: meeting scheduled this turn. Inspect congress show when voting opens."],
            f"Favor: {status.favor} | Resolution vote costs (cumulative): {costs}",
            fragment(f"Proposal details UNKNOWN: {status.proposal_error}", bool(status.proposal_error)),
            fragment(f"Local plan allocation (not acceptance): {status.vote_allocation}", bool(status.vote_allocation)),
        ]
    else:
        status_block = [f"World Congress: Next session in {status.turns_until_next} turns" if status.turns_until_next > 0 else "World Congress: next meeting schedule unknown", f"Favor: {status.favor}"]

    def res_row(ir):
        i, r = ir
        if not status.is_in_session:
            out = r.chosen_label if r.chosen_label in ("A", "B") else "UNKNOWN"
            return f"  {r.name} — Outcome {out}{_w(r.chosen_thing, f' ({r.chosen_thing})')}: {r.effect_a if out == 'A' else r.effect_b if out == 'B' else ''}"
        tgts = [f"[target={t.split(':', 1)[0]}] {t.split(':', 1)[1]}" if ":" in t else t for t in (r.possible_targets or [])]
        return [
            f"Resolution #{i}: {r.name} (hash: {r.resolution_hash})", f"  Target type: {r.target_kind}",
            fragment(f"  Option A: {r.effect_a}", bool(r.effect_a)), fragment(f"  Option B: {r.effect_b}", bool(r.effect_b)),
            fragment(f"  Targets: {', '.join(tgts)}", bool(r.possible_targets)),
        ]

    prop_row = lambda p: [
        f"  {p.name} [{p.category_name} ({p.category}), {p.type_name}, type={p.proposal_type}, emergency={p.emergency_type}]",
        f"  proposal_key: {p.proposal_key}; sender={p.sender_id if p.sender_id is not None else 'NONE'} ({p.sender_name}); target={p.target_id} ({p.target_name})",
        f"  {p.description}",
        f"  Eligible: {p.eligible}; Disabled: {p.disabled}; options: {', '.join(lbl for ok, lbl in ((p.can_upvote, '1=up'), (p.can_downvote, '2=down')) if ok) or 'none'}; restriction: {p.voting_restriction or p.proposal_blocker_type or 'none'} {p.restriction_reason}",
        "  Cumulative favor: " + ", ".join(f"{i+1}={c}" for i, c in enumerate(p.favor_costs)) + f"; max votes: {p.max_votes}",
        fragment(f'  Explicit choice format (choose option/votes): {{"proposal_key": {json.dumps(p.proposal_key, ensure_ascii=False)}, "option": {1 if p.can_upvote else 2}, "votes": 1}}', p.eligible),
    ]
    return render_lines(
        request_review, vote_review, status_block, fragment("", bool(status.resolutions)),
        section(None, enumerate(status.resolutions, 1), res_row, when=bool(status.resolutions)),
        fragment("These are active effects from the last session. Read the new choices when the meeting opens.", bool(status.resolutions) and imminent),
        section("\nProposals:", status.proposals, prop_row, when=bool(status.proposals)),
        fragment("Provide every eligible resolution/proposal once in one votes array. For each resolution supply hash, option (1=A or 2=B), target from the listed choices, and votes. A targetless non-player resolution uses 0. Votes are upper limits. First votes are reserved for all issues, then extra votes are funded in array order within the shared favor budget.", status.is_in_session and bool(status.proposals or status.resolutions)),
    )


def narrate_victory_warnings(vp: lq.VictoryProgress) -> str:
    if not vp.complete or not vp.enabled_known:
        return "Victory warnings unavailable: victory facts or enabled types unknown; use get_victory_progress."
    warnings: list[str] = []
    unknown: set[str] = set() if vp.contacts_known else {"contact status"}
    vn = _victory_number
    for p in vp.players:
        if p.player_id == vp.local_player_id:
            continue
        if "VICTORY_TECHNOLOGY" in vp.enabled_victories:
            vals = (p.spaceports, p.science_vp, p.completed_space_projects)
            if any(v is None for v in (*vals, p.science_vp_needed)):
                unknown.add("science")
            if p.spaceports_verified > 0 or any(v is not None and v > 0 for v in vals):
                near = p.science_vp is not None and p.science_vp_needed is not None and p.science_vp_needed > 0 and p.science_vp / p.science_vp_needed >= 0.75
                warnings.append(f"{p.name}: space race observed | {vn(p.spaceports)} completed spaceport(s) | {vn(p.science_vp)}/{vn(p.science_vp_needed)} VP{_w(near, ' | near requirement (>=75%)')} | completed milestones {vn(p.completed_space_projects)}{_w(p.spaceports is None and p.spaceports_verified > 0, f' | at least {vn(p.spaceports_verified)} verified completed spaceport(s)')}")
        for vkey, ukey, val, req, check, msg in (
            ("VICTORY_CULTURE", "culture", p.culture_visiting, p.culture_required, lambda v, r: v / r >= 0.75, lambda v, r: f"{p.name}: visiting tourists {vn(v)}/{vn(r)} (>=75%)"),
            ("VICTORY_DIPLOMATIC", "diplomatic", p.diplomatic_vp, vp.diplomatic_vp_needed, lambda v, r: v / r >= 0.5, lambda v, r: f"{p.name}: diplomatic {vn(v)}/{vn(r)} VP (>=50%)"),
            ("VICTORY_RELIGIOUS", "religious", p.religion_civilizations, p.religion_civilizations_required, lambda v, r: v > 0 and v >= r - 1, lambda v, r: f"{p.name}: founded religion is majority in {vn(v)}/{vn(r)} civilizations"),
        ):
            if vkey in vp.enabled_victories:
                if val is None or req is None or req <= 0:
                    unknown.add(ukey)
                elif check(val, req):
                    warnings.append(msg(val, req))
    if not warnings and not unknown:
        return ""
    return render_lines("Victory risk (heuristic; not a terminal result):", section(None, warnings, lambda w: f"  {w}"), fragment(f"  Unknown observations: {', '.join(sorted(unknown))}.", bool(unknown)), "Inspect get_victory_progress and reassess the victory route; no exact remaining-turn estimate.")


def narrate_victory_progress(vp: lq.VictoryProgress, *, compact: bool = False) -> str:
    if not vp.players:
        return "No victory data available."
    enabled, vn = vp.enabled_victories, _victory_number
    sec = lambda key, title, jrow, items, cols, text, extra=(): fragment([
        title, fragment(f"JSON rows: {jrow}", compact),
        section(None, items, lambda x: _compact_row(*cols(x)) if compact else text(x)), extra,
    ], key is None or (not vp.enabled_known and not enabled) or key in enabled)
    names = {p.player_id: p.name for p in vp.players}
    warnings = narrate_victory_warnings(vp)
    return render_lines(
        "=== VICTORY PROGRESS ===",
        match((vp.enabled_known and not enabled, "Enabled: none."), (bool(enabled), ["Enabled: " + ", ".join(_VICTORY_NAMES.get(k, k) for k in sorted(enabled)), fragment("Enabled victory set: incomplete/unknown.", not vp.enabled_known)]), default="Enabled victory types: not reported."),
        sec("VICTORY_TECHNOLOGY", "\nSCIENCE", "[player,VP/needed,techs,spaceports,native progress/turn,space progress]; empty rate/progress=not reported.",
            sorted(vp.players, key=lambda p: p.science_vp if p.science_vp is not None else -1, reverse=True),
            lambda p: (p.name, f"{vn(p.science_vp)}/{vn(p.science_vp_needed)}", p.techs_researched, vn(p.spaceports), vn(p.science_rate) if p.science_rate is not None else "", p.space_progress),
            lambda p: f"  {p.name}: {vn(p.science_vp)}/{vn(p.science_vp_needed)} VP | {p.techs_researched} techs | {vn(p.spaceports)} spaceports{_w(p.science_rate is not None, f' | native progress/turn {vn(p.science_rate)}')}{_w(p.space_progress, f' | space progress {p.space_progress}')}",
            section(None, vp.space_projects, lambda pr: f"  {pr.name}: {pr.status}{_w(pr.status == 'building', f' | {vn(pr.progress_pct)}% | {vn(pr.turns_remaining)} turns | {pr.city_name}')}{_w(pr.tech_prereq, f' | prerequisite {pr.tech_prereq} (researched={pr.has_tech})')}{_w(pr.missing_projects, f' | requires {pr.missing_projects}')}{_w(pr.cost, f' | cost {vn(pr.cost)}')}")),
        sec("VICTORY_CONQUEST", "\nDOMINATION (original capitals)", "[player,original capital status].", vp.players,
            lambda p: (p.name, "unknown" if (h := vp.capitals_held.get(p.name)) is None else ("held" if h else "not held")),
            lambda p: f"  {p.name}: original capital {'unknown' if (h := vp.capitals_held.get(p.name)) is None else ('held' if h else 'not held')}"),
        sec("VICTORY_CULTURE", "\nCULTURE", "[player,tourism,domestic tourists,visiting tourists/required].", vp.players,
            lambda p: (p.name, p.tourism, vn(p.staycationers), f"{vn(p.culture_visiting)}/{vn(p.culture_required)}"),
            lambda p: f"  {p.name}: tourism {p.tourism} | domestic tourists {vn(p.staycationers)} | visiting tourists {vn(p.culture_visiting)}/{vn(p.culture_required)}",
            [
                fragment("JSON rows: [player,our tourists from player,their domestic tourists].", compact and bool(vp.our_tourists_from)),
                section(None, vp.our_tourists_from.items(), lambda kv: _compact_row(kv[0], vn(kv[1]), vn(vp.their_staycationers.get(kv[0]))) if compact else f"  Our tourists from {kv[0]}: {vn(kv[1])} | their domestic tourists: {vn(vp.their_staycationers.get(kv[0]))}"),
                fragment([
                    "Native culture observations: met alive civilizations only; same known teams omitted from dominance. Unknown team/API remains unknown; forecasts are not victory confirmation.",
                    fragment("JSON rows: [player,native turns until victory,forecast status]. Nonpositive raw values mean no positive forecast reported.", compact),
                    section(None, [p for p in vp.players if p.player_id in vp.culture_turns_until_victory], lambda p: (
                        lambda t, st: _compact_row(p.name, t, st) if compact else f"  {p.name}: native turns until victory {vn(t)} ({st})"
                    )(vp.culture_turns_until_victory[p.player_id], "unknown" if vp.culture_turns_until_victory[p.player_id] is None else ("native estimate" if vp.culture_turns_until_victory[p.player_id] > 0 else "no positive forecast reported"))),
                    fragment("JSON rows: [source,target,native cultural dominance]; null=unknown.", compact and bool(vp.culture_dominance)),
                    section(None, [(names[s], names[t], d) for s, tgts in vp.culture_dominance.items() if s in names for t, d in tgts.items() if t in names],
                            lambda it: _compact_row(*it) if compact else f"  {it[0]} -> {it[1]}: native cultural dominance {'unknown' if it[2] is None else str(it[2]).lower()}"),
                ], bool(vp.culture_turns_until_victory or vp.culture_dominance)),
            ]),
        sec("VICTORY_RELIGIOUS", f"\nRELIGION (founded {vn(vp.religions_founded)}/{vn(vp.religions_max)})", "[player,majority,native religion cities,founded religion,religion name]; cities=engine statistic; not owned-city count; empty name=not reported.", vp.players,
            lambda p: (p.name, vp.religion_majority.get(p.name, "unknown"), p.religion_cities, p.has_religion if p.has_religion is not None else "unknown", vp.religion_founded_names.get(p.name) or ""),
            lambda p: f"  {p.name}: majority={vp.religion_majority.get(p.name, 'unknown')} | native religion cities {p.religion_cities} (engine statistic; not owned-city count) | founded religion={p.has_religion if p.has_religion is not None else 'unknown'}{_w(vp.religion_founded_names.get(p.name), f' ({vp.religion_founded_names.get(p.name)})')}"),
        sec("VICTORY_DIPLOMATIC", "\nDIPLOMATIC", "[player,VP/needed].", sorted(vp.players, key=lambda p: p.diplomatic_vp if p.diplomatic_vp is not None else -1, reverse=True),
            lambda p: (p.name, f"{vn(p.diplomatic_vp)}/{vn(vp.diplomatic_vp_needed)}"), lambda p: f"  {p.name}: {vn(p.diplomatic_vp)}/{vn(vp.diplomatic_vp_needed)} VP"),
        sec(None, "\nSCORE AND CIVILIZATION DATA", "[player,score,cities,science yield,culture yield,gold yield,military,civics].", sorted(vp.players, key=lambda p: p.score, reverse=True),
            lambda p: (p.name, p.score, p.num_cities, f"{p.science_yield:g}", f"{p.culture_yield:g}", f"{p.gold_yield:+g}", p.military_strength, p.civics_completed),
            lambda p: f"  {p.name}: score {p.score} | {p.num_cities} cities | science {p.science_yield:g} | culture {p.culture_yield:g} | gold {p.gold_yield:+g} | military {p.military_strength} | civics {p.civics_completed}"),
        fragment(sec(None, "\nDEMOGRAPHICS", "[metric,rank,ours,best,average,worst].", vp.demographics.items(),
                     lambda kv: (kv[0], kv[1].rank, f"{kv[1].value:g}", f"{kv[1].best:g}", f"{kv[1].average:g}", f"{kv[1].worst:g}"),
                     lambda kv: f"  {kv[0]}: rank {kv[1].rank} | ours {kv[1].value:g} | best {kv[1].best:g} | average {kv[1].average:g} | worst {kv[1].worst:g}"), bool(vp.demographics)),
        fragment(f"\n{warnings}", bool(warnings)),
    )


def narrate_notification_message(notification: lq.GameNotification) -> str:
    msg, summary = notification.message.strip(), notification.summary.strip()
    if msg and summary == f"LOC_{notification.type_name}_SUMMARY":
        summary = ""
    text = msg if not summary or summary in msg else (summary if not msg or msg in summary else f"{msg} — {summary}")
    if notification.type_name == "NOTIFICATION_GOVERNOR_IDLE":
        text += " [native reminder only, check current assignment and neutralization]"
    if notification.production_head_unknown:
        text = (msg or "Choose production") + " [queue nonempty, current item unknown, completion unconfirmed]"
    if notification.type_name == "NOTIFICATION_UNIT_PROMOTION_AVAILABLE":
        if notification.promotion_unit_present is False:
            text += " [historical notice, unit no longer present in local roster]"
        elif notification.promotion_unit_present is None:
            text += " [unit presence unknown]"
        elif notification.promotion_available is False:
            text += " [historical notice, promotion unavailable now]"
        elif notification.promotion_available is None:
            text += " [promotion eligibility unknown]"
    return text + _w(notification.x >= 0 and notification.y >= 0, f" at ({notification.x},{notification.y})")


def narrate_notifications(notifs: list[lq.GameNotification]) -> str:
    if not notifs:
        return "No active notifications."
    action = [n for n in notifs if n.is_action_required]
    # An undismissed expiry may outlive a renewed alliance. Keep the original
    # turn on historical notifications without changing current blocker status.
    info = defaultdict(list)
    for n in notifs:
        if not n.is_action_required:
            info[n.turn].append(n)
    row = lambda n, m, hl: f"  {m} {narrate_notification_message(n)}{_w(n.resolution_hint, f'  -> {hl}{n.resolution_hint}')}"
    return render_lines(
        fragment("GAME OVER — notification history", notifs[0].game_over),
        section(f"== Action Required ({len(action)}) ==", action, lambda n: row(n, "*", "Use: "), when=bool(action)),
        fragment("", bool(action) and bool(info)),
        *(section(f"== Notifications ({len(group)}) | added {f'T{turn}' if turn >= 0 else 'turn unknown'} ==",
                  group, lambda n: row(n, "-", "")) for turn, group in sorted(info.items(), reverse=True)),
    )


def narrate_move_discoveries(newly_revealed: list[tuple[int, int, dict]], total_new: int) -> str:
    if total_new == 0:
        return ""
    notable = [
        f"  ({x},{y}): " + fields(
            _label(m.get("terrain", ""), "TERRAIN_") + _w(m.get("hills"), " Hills"),
            _label(feature, "FEATURE_") if (feature := m.get("feature")) else None,
            fragment("**[Natural Wonder]**", bool(m.get("natural_wonder"))),
            fragment(f"[{_label(m.get('resource') or '', 'RESOURCE_')}{_RES_MARKERS.get(m.get('resource_class', ''), '')}]", bool(m.get("resource"))),
            *(f"**[{u}]**" for u in (m.get("units") or [])),
            fragment("**[Barbarian Camp!]**", bool(m.get("camp"))),
            fragment("**[Tribal Village]**", bool(m.get("village"))),
            fragment(f"**[City: {m.get('city')}]**", bool(m.get("city"))), sep=" ",
        )
        for x, y, m in newly_revealed if any(m.get(k) for k in ("resource", "units", "camp", "city", "village", "natural_wonder"))
    ]
    if not notable:
        return f"Revealed {total_new} new tiles (no notable features)"
    mundane = total_new - len(notable)
    return render_lines(f"Revealed {total_new} new tiles ({len(notable)} notable):", notable, fragment(f"  + {mundane} mundane tiles", mundane > 0))
