from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import math
import re

from civ_mcp._runtime_helpers import is_int
from civ_mcp.knowledge import read_snapshot

FILTERS = {
    "food": "食物", "science": "科学", "production": "生产力", "culture": "文化值",
    "gold": "金币", "faith": "信仰值", "housing": "住房", "unit": "单位", "improvement": "改良设施", "wonder": "奇观",
}
ALIASES = {**{v: k for k, v in FILTERS.items()}, "文化": "culture", "信仰": "faith", "科研": "science"}
YIELDS = {"YIELD_" + k.upper(): k for k in FILTERS if k not in {"housing", "unit", "improvement", "wonder"}}
_YIELD_TABLES = (("Building_YieldChanges", "BuildingType"), ("Building_YieldChangesBonusWithPower", "BuildingType"),
                 ("Building_CitizenYieldChanges", "BuildingType"), ("Improvement_YieldChanges", "ImprovementType"),
                 ("District_CitizenYieldChanges", "DistrictType"), ("Resource_YieldChanges", "ResourceType"))
_MOD_TABLES = (("BuildingModifiers", "BuildingType"), ("PolicyModifiers", "PolicyType"),
               ("ImprovementModifiers", "ImprovementType"), ("TraitModifiers", "TraitType"))


def _positive(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return False
    return math.isfinite(number) and number > 0


def search(snapshot, cards, query="", filters=None, match="any", limit=20, offset=0):
    filters = [ALIASES.get(v, v) for v in (filters or [])]
    if any(v not in FILTERS for v in filters) or match not in {"any", "all"}:
        raise ValueError("Unknown research filter or match; use " + ", ".join(FILTERS))
    if not (is_int(limit, 1, 100) and is_int(offset, 0)):
        raise ValueError("limit must be 1..100; offset must be nonnegative")
    tables = snapshot["tables"]
    yield_links, arguments, modifier_links = defaultdict(list), defaultdict(dict), defaultdict(list)
    for table, key in _YIELD_TABLES:
        for idx, row in enumerate(tables.get(table, [])):
            if row.get("YieldType") in YIELDS and (row.get("YieldChange") or 0) > 0:
                yield_links[row.get(key)].append((YIELDS[row["YieldType"]], table, idx))
    adjacency = {r.get("ID"): r for r in tables.get("Adjacency_YieldChanges", [])}
    for idx, row in enumerate(tables.get("District_Adjacencies", [])):
        val = adjacency.get(row.get("YieldChangeId"), {})
        if val.get("YieldType") in YIELDS and (val.get("YieldChange") or 0) > 0:
            yield_links[row.get("DistrictType")].append((YIELDS[val["YieldType"]], "District_Adjacencies", idx))
    for row in tables.get("ModifierArguments", []):
        arguments[row.get("ModifierId")][row.get("Name")] = row.get("Value")
    modifiers = {r.get("ModifierId"): r for r in tables.get("Modifiers", [])}
    effect_types = {r["ModifierType"]: r["EffectType"] for r in tables.get("DynamicModifiers", [])}
    for table, key in _MOD_TABLES:
        for idx, row in enumerate(tables.get(table, [])):
            modifier_links[row.get(key)].append((row.get("ModifierId", row.get("ModifierID")), table, idx))

    def effects(entity, seen=None):
        seen, out = set() if seen is None else seen, []
        for mod, table, idx in modifier_links[entity]:
            if mod in seen: continue
            seen.add(mod)
            args = arguments[mod]
            amount = args.get("Amount", args.get("YieldChange", 1))
            modifier = modifiers.get(mod)
            if not modifier:
                continue
            kind = modifier.get("ModifierType", "")
            # The modifier identifier also names its owner (e.g. PLAYER_CULTURE);
            # the dynamic effect identifies the government slot or yield it changes.
            effect = effect_types.get(kind, kind)
            # Purchase and patronage rules use YieldType for the payment currency.
            if "COST" not in effect and "DISCOUNT" not in effect:
                yields = str(args.get("YieldType", "")).split(",")
                amounts = str(amount).split(",")
                if len(yields) == len(amounts):
                    out.extend((YIELDS[y.strip()], table, idx) for y, value in zip(yields, amounts)
                               if y.strip() in YIELDS and _positive(value))
                if _positive(amount):
                    if "HOUSING" in effect: out.append(("housing", table, idx))
                    if "ADJUST" in effect:
                        out.extend((tag, table, idx) for tag in YIELDS.values() if re.search(rf"(?:^|_){tag.upper()}(?:_|$)", effect))
            if (nested := args.get("ModifierId")) and nested not in seen:
                modifier_links[mod] = [(nested, table, idx)]
                out.extend(effects(mod, seen))
        return out

    rows, needle = [], query.casefold().strip()
    research_yield_rules = defaultdict(list)
    for table, amount in (("Improvement_BonusYieldChanges", "BonusYieldChange"), ("Improvement_YieldChanges", "YieldChange"),
                          ("Adjacency_YieldChanges", "YieldChange")):
        for index, row in enumerate(tables.get(table, [])):
            if row.get("YieldType") in YIELDS and (row.get(amount) or 0) > 0:
                for prerequisite in ("PrereqTech", "PrereqCivic"):
                    if row.get(prerequisite):
                        research_yield_rules[row[prerequisite]].append((YIELDS[row["YieldType"]], table, index))
    for card in sorted(cards, key=lambda c: c["id"]):
        ev, unlocks = defaultdict(list), card["rule"].get("unlocks", [])
        for item in unlocks:
            entity, table, facts, ref = item["id"], item["entity_type"], item.get("conditions", {}), item.get("source_ref", {})
            if table == "Units": ev["unit"].append(ref)
            if table == "Improvements": ev["improvement"].append(ref)
            if table == "Buildings" and facts.get("IsWonder"): ev["wonder"].append(ref)
            if (facts.get("Housing") or 0) > 0: ev["housing"].append(ref)
            for tag, src, idx in (*yield_links[entity], *effects(entity)):
                ev[tag].append({"table": src, "row": idx, "via": entity})
        for tag, table, index in research_yield_rules[card["id"]]:
            ev[tag].append({"table": table, "row": index})
        haystack = " ".join([card["id"], *card["names"].values(), card["summary"].get("description", ""), *(n for u in unlocks for n in u.get("names", {}).values())]).casefold()
        if (needle and needle not in haystack) or (filters and not (all if match == "all" else any)(v in ev for v in filters)):
            continue
        rows.append({"id": card["id"], "names": card["names"], "description": card["summary"].get("description", ""),
                     "tags": sorted(ev), "match_evidence": dict(ev),
                     "unlocks": [{k: v for k, v in u.items() if k != "conditions"} for u in unlocks],
                     "prerequisites": card["rule"].get("prerequisites", []), "facts": card["rule"].get("facts", {})})
    return {"status": "found" if rows else "not_found", "total": len(rows), "offset": offset, "limit": limit,
            "truncated": offset + limit < len(rows), "results": rows[offset:offset + limit], "filters": filters, "match": match,
            "missing_filter_tables": [] if "Improvement_BonusYieldChanges" in tables else ["Improvement_BonusYieldChanges"],
            "filter_scope": "Direct unlocks, explicit research-gated yield and adjacency definitions, and positive yield/housing modifier associations; conditions and civilization ownership are not evaluated"}


def query(root: Path, kind: str, **options):
    if kind not in {"technology", "civic"}:
        raise ValueError("kind must be technology or civic")
    topic = "technologies" if kind == "technology" else "civics"
    with read_snapshot(root, topics=(topic,)) as source:
        return search(source.snapshot, source.documents[topic]["cards"], **options) | {
            "profile": source.profile, "snapshot_sha256": source.source_reference["sha256"],
            "current_session_verified": False, "kind": kind,
        }
