"""Single-unit observations against an isolated native UI."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_unit_promotion_candidates import PromotionReadConn
from test_unit_tasks import TaskConn


def observe(patch="", requested=1441796):
    conn = PromotionReadConn("""
unit.GetAbility=function() return {GetAbilities=function() return {6,2} end} end
GameInfo.UnitAbilities={[6]={UnitAbilityType="ABILITY_ZOC"},[2]={UnitAbilityType="ABILITY_CITY_CAPTURE"}}
unit.GetReligiousHealCharges=function()return 0 end
unit.GetSpreadCharges=function()error("not supported") end
unit.GetMovementMovesRemaining=function()return .5 end
unit.GetAttacksRemaining=function()return 0 end
unit.IsReadyToMove=function()return false end
UnitPropertyKeys={LifespanRemaining=123}
unit.GetProperty=function(u,k) assert(k==123) return 3 end
UnitManager.GetActivityType=function()return -1 end
""" + patch)
    report = asyncio.run(GameState(conn).get_unit_status(requested))
    assert conn.lua.eval("writes")==0
    return report


def test_unit_specific_abilities_and_independent_zero_false_and_unknown():
    result = observe()
    assert result["status"] == "partial"
    data = result["data"]
    assert data["unit_type"] == "UNIT_APOSTLE" and data["unit_id"] == 1441796
    assert data["abilities"] == ["ABILITY_CITY_CAPTURE", "ABILITY_ZOC"]
    assert data["lifespan"] == 3 and data["movement_moves"] == .5
    assert data["attacks"] == data["heal_charges"] == 0
    assert data["ready"] is False and data["activity"] == -1
    assert data["spread_charges"] is None and "spread_charges" in result["unknown_fields"]
    assert "ready" not in result["unknown_fields"]


@pytest.mark.parametrize("patch", [
    "fullid=4", "owner=1", "unit.GetMovesRemaining=function() turn=73 return 2 end",
    "unit.GetAttackRange=function()end;unit.GetProperty=function()x=41 end",
    "unit.GetAbility=function()seed=0 end", "unit.IsReadyToMove=function()unitType=8 end",
])
def test_recycled_unit_or_changed_scope_never_yields_a_snapshot(patch):
    result = observe(patch)
    assert result["status"] == "unknown" and result["data"] is None


@pytest.mark.parametrize("values,expected", [
    ("{}", []), ("{[2]=6}", None), ("{2,2}", None), ("{2,8}", None), ("false", None),
])
def test_ability_list_is_complete_or_unknown(values, expected):
    result = observe("unit.GetAbility=function()return {GetAbilities=function()return "+values+" end}end")
    assert result["data"]["abilities"] == expected


@pytest.mark.parametrize("requested", [True, -1, 0.5, "4", 2**64])
def test_bad_id_does_not_send_a_query(requested):
    assert observe(requested=requested)["status"] == "error"


class ScoutConn(TaskConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
GameInfo.Units={[1]={UnitType="UNIT_SCOUT"}}
u.GetType=function() return 1 end
u.IsAutomated=function() return false end
""")
        self.core = PromotionReadConn("""
turn,seed,fullid,x,y=41,719665280,196608,19,17
GameInfo.Units[7].UnitType="UNIT_SCOUT"
GameInfo.UnitOperations={UNITOPERATION_AUTOMATE_EXPLORE={Hash=-1676983098,Index=1}}
unit.GetType=unit.GetUnitType
unit.GetOperationType=function() return op end
unit.HasPendingOperations=function() return pending end
op,pending=-1,false
Players={[0]={GetUnits=function() return {FindID=function(_,id) assert(id==196608);return unit end} end}}
""")

    async def execute_in_named_state(self, context, source):
        if context == "InGame":
            return await self.execute_write(source)
        assert context == "GameCore_Tuner"
        self.core.rows.clear()
        self.core.lua.execute(source)
        return list(self.core.rows)


def test_scout_active_operation_is_read_each_turn_independently_of_request_and_position():
    conn = ScoutConn()
    state = GameState(conn)

    def active():
        report = asyncio.run(state.get_unit_status(196608))
        assert "auto_exploring" not in report["unknown_fields"]
        return report["data"]["auto_exploring"]

    assert active() is False
    assert "request accepted" in asyncio.run(state.automate_explore(196608))
    assert active() is False
    conn.lua.execute("u.GetX=function() return 22 end;u.moves=0")
    conn.core.lua.execute("x=22;op=-1676983098;pending=true")
    assert active() is True
    conn.lua.execute("turn=42;u.moves=6")
    conn.core.lua.execute("turn=42;moves=6")
    next_turn = asyncio.run(state.get_unit_status(196608))["data"]
    assert (next_turn["turn"], next_turn["x"], next_turn["moves"], next_turn["auto_exploring"]) == (42, 22, 6, True)
    conn.core.lua.execute("GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Hash=27;op=27")
    assert active() is True
    conn.core.lua.execute("op=10;GameInfo.UnitOperations[10]={Hash=10,OperationType='UNITOPERATION_MOVE_TO'}")
    assert active() is False
    conn.core.lua.execute("op=-1;pending=false")
    assert active() is False
    assert conn.lua.eval("#submissions") == 1 and conn.core.lua.eval("writes") == 0


@pytest.mark.parametrize("change", [
    "op=-1", "pending=false", "pending=1", "op=nil", "op=1", "op='-1676983098'",
    "unit.GetOperationType=nil", "unit.HasPendingOperations=function() error('busy') end",
    "turn=42", "seed=123", "owner=1", "fullid=262144", "x=20", "y=18",
    "Game.GetLocalPlayer=function() return 1 end",
    "PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_CHINA' end",
    "GameInfo.Units[7].UnitType='UNIT_SKIRMISHER'",
    "unit.GetOperationType=function()turn=42;return op end",
    "unit.HasPendingOperations=function() fullid=262144;return true end",
])
def test_scout_operation_conflict_or_changed_identity_preserves_only_ui_facts(change):
    conn = ScoutConn()
    conn.core.lua.execute("op=-1676983098;pending=true;" + change)
    report = asyncio.run(GameState(conn).get_unit_status(196608))
    assert report["status"] == "partial" and report["data"]["unit_id"] == 196608
    assert report["data"]["auto_exploring"] is None and "auto_exploring" in report["unknown_fields"]
    assert conn.lua.eval("#submissions") == conn.core.lua.eval("writes") == 0


@pytest.mark.parametrize("failure", ["disconnected", "duplicate", "wrong_turn", "wrong_id", "non_boolean"])
def test_scout_unavailable_or_unbound_core_reply_does_not_override_the_ui_report(failure):
    class DamagedReply(ScoutConn):
        async def execute_in_named_state(self, context, source):
            rows = await super().execute_in_named_state(context, source)
            if context != "GameCore_Tuner":
                return rows
            if failure == "disconnected":
                raise OSError("core unavailable")
            if failure == "duplicate":
                return rows + rows
            payload = json.loads(rows[0].split("|", 1)[1])
            key, value = {"wrong_turn": ("turn", 40), "wrong_id": ("unit_id", 0),
                          "non_boolean": ("auto_exploring", 1)}[failure]
            payload[key] = value
            return ["SCOUT_OPERATION|" + json.dumps(payload)]

    report = asyncio.run(GameState(DamagedReply()).get_unit_status(196608))
    assert report["status"] == "partial" and report["data"]["turn"] == 41
    assert report["data"]["auto_exploring"] is None and "auto_exploring" in report["unknown_fields"]
