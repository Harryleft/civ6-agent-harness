"""Property-based tests for combat preview, unit promotions, pillage building lists, and tile actions.

Bug families covered:
- Combat preview binding strict token/owner/unit/coords/HP & refusal reason validation (7ece823c, 29ef3b64, 02c10a39)
- Unit promotion report schema, candidate set/catalog bijection, and three-valued can_select_now (07f062fb, f73c0d1e)
- Pillage Lua building list completeness: rejects sparse/duplicate building IDs instead of silent truncation (d8cbdd66)
- Adjacent vs same-tile improvement preconditions in Lua 5.1: invalid targets refuse with 0 RequestOperation calls (working tree)
"""
from __future__ import annotations

import json
import math

from hypothesis import example, given, settings, strategies as st
from lupa.lua51 import LuaRuntime

from civ_api import combat_preview, pillage, tile_actions, unit_promotions


@given(
    token=st.sampled_from(["tok1", "tok2"]),
    row_token=st.sampled_from(["tok1", "tok2", "bad"]),
    mode=st.sampled_from(["MELEE", "RANGED", "BOMBARD", "AIR", "INVALID"]),
    owner=st.integers(min_value=0, max_value=10),
    row_owner=st.integers(min_value=0, max_value=10),
    unit_id=st.integers(min_value=1, max_value=200),
    target_owner=st.integers(min_value=0, max_value=70),
    target_kind=st.sampled_from(["unit", "city", "district", "building"]),
    x=st.integers(min_value=0, max_value=40),
    y=st.integers(min_value=0, max_value=40),
    actor_hp=st.sampled_from(["100", "50.5", "0", "-1", "nan", "inf"]),
    target_hp=st.sampled_from(["100", "12.5", "0", "-5", "nan"]),
    duplicate=st.booleans(),
)
@example("tok1", "tok1", "MELEE", 0, 0, 1, 1, "district", 0, 0, "100", "100", False)
@example("tok1", "tok1", "AIR", 0, 0, 1, 1, "district", 0, 0, "100", "0", False)
@example("tok1", "tok1", "MELEE", 0, 0, 1, 1, "unit", 0, 0, "100", "0", False)
@example("tok1", "tok1", "MELEE", 0, 0, 1, 1, "building", 0, 0, "100", "100", False)
@settings(max_examples=150, deadline=None)
def test_combat_preview_parse_binding_enforces_exact_scope_and_target_hp(
    token, row_token, mode, owner, row_owner, unit_id, target_owner, target_kind, x, y, actor_hp, target_hp, duplicate
):
    line = "|".join([
        "COMBAT_PREVIEW_BINDING", row_token, mode,
        str(row_owner), str(unit_id), "1", "1", str(row_owner), "10", "1",
        target_kind,
        str(target_owner), "99", str(x), str(y), str(target_owner), "20", "2",
        actor_hp, target_hp,
    ])
    lines = [line, line] if duplicate else [line]
    parsed = combat_preview.parse_binding(lines, token, unit_id, x, y, owner)

    def pos_finite(s: str) -> bool:
        try:
            v = float(s)
            return math.isfinite(v) and v > 0
        except ValueError:
            return False

    valid = (
        not duplicate
        and row_token == token
        and mode in {"MELEE", "RANGED", "BOMBARD", "AIR"}
        and target_kind in {"unit", "city", "district"}
        and row_owner == owner
        and target_owner != owner
        and 0 <= target_owner <= 63
        and pos_finite(actor_hp)
        and (pos_finite(target_hp) or (target_kind in {"city", "district"} and target_hp == "0"))
    )
    if valid:
        assert parsed is not None
        assert parsed["mode"] == mode
        assert parsed["target"]["kind"] == target_kind
        assert parsed["attacker"]["id"] == unit_id
        assert (parsed["target"]["x"], parsed["target"]["y"]) == (x, y)
    else:
        assert parsed is None


@given(
    token=st.sampled_from(["tok1", "tok2"]),
    row_token=st.sampled_from(["tok1", "tok2"]),
    reason=st.sampled_from([
        "NO_MOVES", "NO_ATTACKS_REMAINING", "RANGED_TARGET_UNAVAILABLE",
        "ZOC", "ATTACK_BLOCKED", "ATTACK_DEFERRED", "INVENTED_REASON",
    ]),
    detail=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=0, max_size=20),
)
@settings(max_examples=100, deadline=None)
def test_combat_preview_parse_refusal_accepts_only_known_reasons_for_matching_token(token, row_token, reason, detail):
    """parse_refusal accepts only registered refusal codes bound to the exact token."""
    line = f"COMBAT_PREVIEW_INELIGIBLE|{row_token}|{reason}|{detail}"
    parsed = combat_preview.parse_refusal(line, token)
    known = {"NO_MOVES", "NO_ATTACKS_REMAINING", "RANGED_TARGET_UNAVAILABLE", "ZOC", "ATTACK_BLOCKED", "ATTACK_DEFERRED"}
    if row_token == token and reason in known:
        assert parsed == (f"{reason}: {detail}" if detail else reason)
    else:
        assert parsed is None


@given(
    unit_id=st.integers(min_value=65536, max_value=200000),
    ui_set=st.sets(st.integers(min_value=0, max_value=5), max_size=4),
    cur_set=st.sets(st.integers(min_value=0, max_value=5), max_size=4),
    can_promote_now=st.one_of(st.none(), st.booleans()),
    core_busy=st.one_of(st.none(), st.booleans()),
    has_flags=st.lists(st.one_of(st.none(), st.booleans()), min_size=6, max_size=6),
    extra_frame=st.booleans(),
    drop_catalog_item=st.booleans(),
)
@settings(max_examples=120, deadline=None)
def test_unit_promotions_parse_enforces_catalog_bijection_and_three_valued_selectability(
    unit_id, ui_set, cur_set, can_promote_now, core_busy, has_flags, extra_frame, drop_catalog_item
):
    """Promotion parser enforces single-frame envelope, candidate-catalog bijection, and exact three-valued can_select_now."""
    union = sorted(ui_set | cur_set)
    promos = [
        {
            "index": idx,
            "promotion_type": f"PROMOTION_TEST_{idx}",
            "name": f"Promo {idx}",
            "description": f"Desc {idx}",
            "has_promotion": has_flags[idx],
        }
        for idx in union
    ]
    if drop_catalog_item and promos:
        promos.pop()

    unknown = [f"promotion.{idx}.has_promotion" for idx in union if has_flags[idx] is None]
    if can_promote_now is None:
        unknown.append("current.allowed")
    if core_busy is None:
        unknown.append("core_busy")
    payload = {
        "schema_version": 1,
        "status": "partial" if unknown else "ready",
        "requested_unit_id": unit_id,
        "identity": {
            "player_id": 0,
            "civilization": "CIVILIZATION_SUMERIA",
            "seed": 42,
            "turn": 10,
            "unit_id": unit_id,
            "unit_index": unit_id % 65536,
            "unit_type": "UNIT_WARRIOR",
            "x": 5,
            "y": 5,
        },
        "can_offer_promotions": True,
        "can_promote_now": can_promote_now,
        "core_busy": core_busy,
        "ui_candidates": sorted(ui_set),
        "current_candidates": sorted(cur_set),
        "promotions": promos,
        "moves": 2.0,
        "xp": 15.0,
        "xp_needed": 15.0,
        "owned_promotions": [p["promotion_type"] for p in promos if p["has_promotion"]],
        "unknown_fields": unknown,
    }
    if unknown:
        # The same incomplete evidence must not pass as a complete observation.
        unmarked = dict(payload, status="ready", unknown_fields=[])
        assert unit_promotions.parse(["UNIT_PROMOTIONS|" + json.dumps(unmarked)], unit_id).status == "unknown"
    lines = ["UNIT_PROMOTIONS|" + json.dumps(payload)]
    if extra_frame:
        lines.append("EXTRA_FRAME|unexpected")

    parsed = unit_promotions.parse(lines, unit_id=unit_id)
    mismatch = drop_catalog_item and bool(union)
    if extra_frame or mismatch:
        assert parsed.status == "unknown"
    else:
        assert parsed.status == ("partial" if unknown else "ready")
        assert len(parsed.promotions) == len(union)
        for opt in parsed.promotions:
            in_cur = opt.index in cur_set
            checks = (
                in_cur,
                can_promote_now,
                None if opt.has_promotion is None else (not opt.has_promotion),
                None if core_busy is None else (not core_busy),
            )
            expected_sel = False if False in checks else (True if all(c is True for c in checks) else None)
            assert opt.can_select_now is expected_sel


@given(
    building_ids=st.lists(st.integers(min_value=0, max_value=20), min_size=1, max_size=6),
    pillaged_flags=st.lists(st.booleans(), min_size=6, max_size=6),
    make_sparse=st.booleans(),
)
@settings(max_examples=80, deadline=None)
def test_lua_pillage_state_rejects_sparse_or_duplicate_building_lists(building_ids, pillaged_flags, make_sparse):
    """In real Lua 5.1, pillageState rejects sparse or duplicate building ID lists instead of silently truncating."""
    lua = LuaRuntime()
    g = lua.globals()
    # Build Lua table for GetBuildingsAtLocation
    tbl = lua.table()
    for i, bid in enumerate(building_ids, start=1):
        key = i + 1 if (make_sparse and i == len(building_ids)) else i
        tbl[key] = bid

    pillaged_map = {bid: pillaged_flags[i % 6] for i, bid in enumerate(building_ids)}
    g._ids_tbl = tbl
    g._is_pillaged = lambda bid: pillaged_map[bid]
    lua.execute(
        """
        local plotObj = {
            GetOwner = function() return 1 end,
            GetIndex = function() return 42 end,
            GetImprovementType = function() return -1 end,
            GetDistrictType = function() return 3 end,
            IsImprovementPillaged = function() return false end,
        }
        Map = { GetPlot = function() return plotObj end }
        local cityObj = {
            GetID = function() return 7 end,
            GetOwner = function() return 1 end,
            GetDistricts = function() return { IsPillaged = function() return false end } end,
            GetBuildings = function()
                return {
                    GetBuildingsAtLocation = function() return _ids_tbl end,
                    IsPillaged = function(_, id) return _is_pillaged(id) end,
                }
            end,
        }
        Cities = { GetPlotPurchaseCity = function() return cityObj end }
        _unit = { GetX = function() return 5 end, GetY = function() return 5 end }
        """
    )
    fn = lua.execute(pillage._LUA_PILLAGE_STATE + "return function() return pcall(pillageState, _unit) end")
    ok, res = fn()

    has_dup = len(building_ids) != len(set(building_ids))
    if has_dup or make_sparse:
        assert ok is False
    else:
        assert ok is True
        for bid in building_ids:
            assert f"building:{bid}:{str(pillaged_map[bid]).lower()}" in res.fingerprint


@given(
    adjacent_flag=st.booleans(),
    pass_coords=st.booleans(),
    distance=st.integers(min_value=0, max_value=3),
    visible=st.booleans(),
    pillaged=st.booleans(),
)
@settings(max_examples=80, deadline=None)
def test_lua_tile_action_refuses_invalid_adjacent_or_pillaged_targets_without_submitting(
    adjacent_flag, pass_coords, distance, visible, pillaged
):
    """In real Lua 5.1, build_tile_action never calls RequestOperation when adjacency/visibility/pillage preconditions fail."""
    lua = LuaRuntime()
    g = lua.globals()
    out = []
    g.print = lambda *args: out.append(" ".join(str(a) for a in args))
    g._adj = adjacent_flag
    g._dist = distance
    g._vis = visible
    g._pillaged = pillaged
    g._submitted = 0
    lua.execute(
        """
        UI = { IsGameCoreBusy = function() return false end }
        Game = { GetLocalPlayer = function() return 0 end, GetCurrentGameTurn = function() return 10 end }
        GameConfiguration = { GetValue = function() return 42 end }
        PlayerConfigurations = { [0] = { GetCivilizationTypeName = function() return "CIVILIZATION_CHINA" end } }
        UnitOperationTypes = { PARAM_X = 1, PARAM_Y = 2, PARAM_IMPROVEMENT_TYPE = 3 }
        GameInfo = {
            UnitOperations = {
                UNITOPERATION_BUILD_IMPROVEMENT = { Hash = 100 },
                UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT = { Hash = 101 },
            },
            Units = { [1] = { UnitType = "UNIT_BUILDER" } },
            Improvements = { IMPROVEMENT_GREAT_WALL = { Index = 9, Hash = 900, ImprovementType = "IMPROVEMENT_GREAT_WALL" } },
            Improvements_XP2 = { IMPROVEMENT_GREAT_WALL = { BuildOnAdjacentPlot = _adj } },
            Improvement_ValidBuildUnits = function()
                local done = false
                return function()
                    if done then return nil end
                    done = true
                    return { ImprovementType = "IMPROVEMENT_GREAT_WALL", UnitType = "UNIT_BUILDER", ConsumesCharge = true, ValidRepairOnly = false }
                end
            end,
        }
        local unit = {
            GetOwner = function() return 0 end,
            GetID = function() return 65537 end,
            GetType = function() return 1 end,
            GetX = function() return 5 end,
            GetY = function() return 5 end,
            GetBuildCharges = function() return 3 end,
        }
        UnitManager = {
            GetUnit = function() return unit end,
            CanStartOperation = function() return true end,
            RequestOperation = function() _submitted = _submitted + 1 end,
        }
        Map = {
            GetPlot = function(x, y)
                return {
                    GetX = function() return x end,
                    GetY = function() return y end,
                    GetIndex = function() return y * 40 + x end,
                    GetOwner = function() return 0 end,
                    GetImprovementType = function() return -1 end,
                    IsImprovementPillaged = function() return _pillaged end,
                }
            end,
            GetPlotDistance = function() return _dist end,
        }
        PlayersVisibility = { [0] = { IsVisible = function() return _vis end } }
        local function ev() return { Add = function() end, Remove = function() end } end
        Events = {
            UnitOperationStarted = ev(),
            UnitOperationAdded = ev(),
            UnitOperationDeactivated = ev(),
            UnitChargesChanged = ev(),
            UnitRemovedFromMap = ev(),
        }
        """
    )
    coords = (6, 5) if pass_coords else None
    code = tile_actions.build_tile_action(65537, "improve", "IMPROVEMENT_GREAT_WALL", "tok_tile", coordinates=coords)
    lua.execute(code)

    valid = (
        (pass_coords == adjacent_flag)
        and (not pass_coords or (distance == 1 and visible))
        and (not pillaged)
    )
    if valid:
        assert g._submitted == 1
        assert any(line.startswith("OK:") for line in out)
    else:
        assert g._submitted == 0
        assert any(line.startswith("ERR:") for line in out)
