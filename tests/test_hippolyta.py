"""Hippolyta's plot command through unit_action and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, server
from civ_api import parse_command
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class HippolytaConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lua.execute("""
unit.GetOwner=function() return 0 end
GameInfo.Units[1].UnitType="UNIT_HERO_HIPPOLYTA"
UnitPropertyKeys={LifespanRemaining="life"}
life=7
unit.GetProperty=function(_,key) assert(key=="life");return life end
GameInfo.Units[2]={Combat=30,RangedCombat=0,Bombard=0}
target={id=131079,moves=0,attacks=0,maximum=4,
 GetOwner=function() return 0 end,GetType=function() return 2 end,
 GetID=function(self) return self.id end,GetX=function() return 18 end,GetY=function() return 17 end,
 GetMaxMoves=function(self) return self.maximum end,GetMovesRemaining=function(self) return self.moves end,
 GetAttacksRemaining=function(self) return self.attacks end}
stack={target}
MapLayers={ANY=5}
Units={GetUnitsInPlotLayerID=function(tx,ty,layer)
 assert(tx==18 and ty==17 and layer==5);return stack end}
UnitManager.GetUnit=function(owner,slot)
 if owner==0 and slot==6 then return unit end
 if owner==0 and slot==7 then return target end
end
CityCommandResults={PLOTS="plots"}
UnitCommandTypes={RESTORE_UNIT_MOVES=-51,PARAM_X=4,PARAM_Y=5}
allowed,plots=true,{17018}
UnitManager.GetCommandTargets=function(actor,cmd)
 assert(actor==unit and cmd==-51);return {plots=plots} end
UnitManager.CanStartCommand=function(actor,cmd,p)
 assert(actor==unit and cmd==-51 and p[4]==18 and p[5]==17)
 checked=p
 if onCheck then onCheck() end
 return allowed
end
function restore() target.moves=target.maximum;target.attacks=1 end
Events=Events or {}
Events.UnitCommandStarted={Add=function(f) onStart=f end,Remove=function(f) if f==onStart then onStart=nil end end}
UnitManager.RequestCommand=function(actor,cmd,p)
 if not skipStart then onStart(actor:GetOwner(),actor:GetID(),cmd) end
 assert(actor==unit and cmd==-51 and p==checked)
 submissions=submissions+1;allowed=false
 if not deferred then restore() end
 if interrupted then error("interrupted") end
end
""")


def command(state, x=18, y=17):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 851974, "restore_unit_moves", x, y))


def test_command_and_next_turn():
    conn = HippolytaConn()
    state = GameState(conn)
    result = command(state)
    assert result.startswith("UNIT_MOVES_RESTORED|"), result
    assert "target:131079" in result and "moves:0->4" in result and "attacks:0->1" in result
    conn.lua.execute("target.moves=1")
    assert "CANNOT_RESTORE" in command(state)
    assert conn.lua.eval("submissions") == 1
    conn.lua.execute("turn=turn+1;life=life-1;allowed=true")
    assert "moves:1->4" in command(state)
    assert conn.lua.eval("submissions") == 2


def test_registered_command_and_missing_coordinate():
    intent = parse_command("unit restore-unit-moves 851974 18 17 --dry-run")
    assert intent.tool == "unit_action" and intent.dry_run
    assert intent.arguments == dict(unit_id=851974, action="restore_unit_moves", target_x=18, target_y=17)
    conn = HippolytaConn()
    assert "requires" in command(GameState(conn), y=None)
    assert conn.lua.eval("submissions") == 0


@pytest.mark.parametrize("change", [
    'GameInfo.Units[1].UnitType="UNIT_SPEARMAN"', 'unit.GetID=function() return 917510 end',
    'life=0', 'life=nil', 'allowed=false', 'allowed=nil', 'allowed=1', 'plots={17017}',
    'plots={17018,17018}', 'stack={}', 'target.attacks=nil', 'target.moves=nil',
    'PlayersVisibility[0].IsVisible=function() return false end',
    'onCheck=function() target.id=196615 end', 'onCheck=function() target.moves=1 end',
    'onCheck=function() x=x+1 end', 'onCheck=function() turn=turn+1 end',
])
def test_ineligible_or_changed_before_request(change):
    conn = HippolytaConn()
    conn.lua.execute(change)
    state = GameState(conn)
    result = command(state)
    assert "RESTORE_UNIT_MOVES_REFUSED" in result, result
    assert conn.lua.eval("submissions") == 0 and state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "turn=turn+1", "life=0", "unit.GetID=function() return 917510 end",
    "stack={}", "target.id=196615", "target.GetType=function() return 3 end",
    "target.moves=3", "target.attacks=0", "target.attacks=nil",
])
def test_incomplete_effect_or_changed_identity_stays_pending(change):
    conn = HippolytaConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in command(state)
    conn.lua.execute("restore();" + change)
    assert "OUTCOME_UNKNOWN" in command(state)
    assert conn.lua.eval("submissions") == 1


def test_attack_only_restoration_on_stacked_plot():
    conn = HippolytaConn()
    conn.lua.execute("""
target.moves=target.maximum
escort=setmetatable({id=131080,moves=2,attacks=1},{__index=target})
stack={escort,target}
""")
    result = command(GameState(conn))
    assert "target:131079|moves:4->4|attacks:0->1" in result, result


def test_civilian_can_regain_only_movement():
    conn = HippolytaConn()
    conn.lua.execute("GameInfo.Units[2].Combat=0;restore=function() target.moves=target.maximum end")
    assert "moves:0->4|attacks:0->0" in command(GameState(conn))


def test_deferred_effect_is_confirmed_once():
    conn = HippolytaConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in command(state)
    assert "OUTCOME_UNKNOWN" in command(state, x=17)
    conn.lua.execute("restore()")
    assert command(state).startswith("UNIT_MOVES_RESTORED|")
    assert conn.lua.eval("submissions") == 1


def test_lost_observation_does_not_repeat_command():
    conn = HippolytaConn()
    state = GameState(conn)
    conn.lose_observation = True
    assert "OUTCOME_UNKNOWN" in command(state)
    assert command(state).startswith("UNIT_MOVES_RESTORED|")
    assert conn.lua.eval("submissions") == 1


def test_interrupted_request_does_not_replay_or_assume_success():
    conn = HippolytaConn()
    state = GameState(conn)
    conn.lua.execute("interrupted=true")
    assert "OUTCOME_UNKNOWN" in command(state)
    assert "OUTCOME_UNKNOWN" in command(state)
    assert conn.lua.eval("submissions") == 1


def test_devotion_queues_the_hero_project():
    from test_set_city_production import production_engine

    conn = production_engine()
    conn.lua.execute("""
local project={Hash=71,Index=12,ProjectType="PROJECT_CREATE_HERO_HIPPOLYTA"}
GameInfo.Projects={[71]=project,PROJECT_CREATE_HERO_HIPPOLYTA=project}
CityOperationTypes.PARAM_PROJECT_TYPE="project"
CityManager.RequestOperation=function(c,op,params) table.insert(submissions,params.project) end
local q=city:GetBuildQueue()
q.GetCurrentProductionTypeHash=function() return submissions[1] or 22 end
q.GetAt=function() return {Directive=CityProductionDirectives.PROJECT,ProjectType=12} end
""")
    result = asyncio.run(GameState(conn).set_city_production(65537, "PROJECT", "PROJECT_CREATE_HERO_HIPPOLYTA"))
    assert result.startswith("PRODUCING|PROJECT_CREATE_HERO_HIPPOLYTA"), result
    assert conn.lua.eval("#submissions==1 and submissions[1]==71")


def test_recall_requires_faith_payment_and_new_hero_identity():
    from test_item_purchase_confirmation import PurchaseConn

    conn = PurchaseConn()
    conn.lua.execute("""
GameInfo.Units.UNIT_HERO_HIPPOLYTA={UnitType='UNIT_HERO_HIPPOLYTA',Hash=1002,Index=12,PurchaseYield='YIELD_FAITH'}
GameInfo.Units.UNIT_ARCHER=nil
deferred=true
""")
    state = GameState(conn)

    def recall():
        return asyncio.run(state.purchase_item(65537, "UNIT", "UNIT_HERO_HIPPOLYTA", "YIELD_FAITH"))

    assert "OUTCOME_UNKNOWN" in recall()
    conn.lua.execute("faith=faith-cost")
    assert "OUTCOME_UNKNOWN" in recall()
    conn.lua.execute("newUnit(262144,12,10,10)")
    result = recall()
    assert result.startswith("PURCHASED|UNIT_HERO_HIPPOLYTA") and "unit:262144" in result, result
    assert conn.lua.eval("#submissions==1 and submissions[1].yield==5")


def test_lost_submission_reply_uses_existing_receipt():
    conn = HippolytaConn()
    state = GameState(conn)
    execute = conn.execute_write

    async def lose_reply(code):
        before = conn.lua.eval("submissions")
        rows = await execute(code)
        if conn.lua.eval("submissions") > before:
            raise ConnectionError("command reply lost")
        return rows

    conn.execute_write = lose_reply
    assert "OUTCOME_UNKNOWN" in command(state)
    assert command(state).startswith("UNIT_MOVES_RESTORED|")
    assert conn.lua.eval("submissions") == 1


def test_observed_replacement_in_same_slot_invalidates_original_target():
    conn = HippolytaConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in command(state)
    conn.lua.execute("target.id=196615;restore()")
    assert "OUTCOME_UNKNOWN" in command(state)
    conn.lua.execute("target.id=131079")
    assert "OUTCOME_UNKNOWN" in command(state)
    assert conn.lua.eval("submissions") == 1
