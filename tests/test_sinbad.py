"""Sinbad through unit_action, GameState and Lua 5.1 with isolated engine fakes."""
import asyncio

import pytest

from civ_api import GameState, server
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.fixture
def raid():
    c = MovementConn()
    c.lose_observation = False
    c.lua.execute('''
moves,charges,life,gold,allowed=3,2,12,120.5,true
GameInfo.Units[1]={UnitType="UNIT_HERO_SINBAD",Domain="DOMAIN_SEA"}
GameInfo.Units[2]={UnitType="UNIT_GALLEY",Domain="DOMAIN_SEA"}
UnitPropertyKeys={LifespanRemaining="life"}
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return moves end
unit.GetActionCharges=function() return charges end
unit.GetProperty=function(_,k) assert(k=="life");return life end
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
Players[0].GetDiplomacy=function() return {IsAtWarWith=function(_,id) return id==1 end} end
Players[1]={IsBarbarian=function() return false end}
ship={id=65543,damage=15,GetID=function(s) return s.id end,GetType=function() return 2 end,
 GetOwner=function() return 1 end, GetX=function() return 18 end,GetY=function() return 17 end,
 GetDamage=function(s) return s.damage end,GetMaxDamage=function() return 100 end}
UnitManager.GetUnit=function(o,i) if o==0 and i==6 then return unit elseif o==1 and i==7 then return ship end end
PlayersVisibility[0].IsUnitVisible=function(_,u) return u==ship end
MapLayers={ANY=3}
Units={GetUnitsInPlotLayerID=function(tx,ty,l) assert(tx==18 and ty==17 and l==3);return {ship} end}
Events.UnitRemovedFromMap={Add=function(f) removed=f end,Remove=function(f) if f==removed then removed=nil end end}
improvement=-1
GameInfo.Improvements={[5]={ImprovementType="IMPROVEMENT_BARBARIAN_CAMP"}}
local plot=Map.GetPlot
Map.GetPlot=function(tx,ty) local p=plot(tx,ty);p.GetImprovementType=function() return improvement end;return p end
Map.GetPlotDistance=function(ax,ay,bx,by) return math.abs(ax-bx)+math.abs(ay-by) end
UnitCommandTypes={NAVAL_GOLD_RAID=29,PARAM_X="tx",PARAM_Y="ty"}
CityCommandResults={PLOTS="tiles"}
targets={17018}
UnitManager.GetCommandTargets=function(u,cmd) assert(u==unit and cmd==29);return {tiles=targets} end
UnitManager.CanStartCommand=function(u,cmd,p)
 assert(u==unit and cmd==29 and p.tx==18 and p.ty==17)
 if change then change() end
 return allowed
end
function resolve()
 charges,moves,gold=charges-1,0,gold+345
 if improvement==5 then improvement=-1
 elseif lethal then removed(1,ship.id);ship=nil
 else ship.damage=ship.damage+50 end
end
Events=Events or {}
Events.UnitCommandStarted={Add=function(f) onStart=f end,Remove=function(f) if f==onStart then onStart=nil end end}
UnitManager.RequestCommand=function(u,cmd,p)
 if not skipStart then onStart(u:GetOwner(),u:GetID(),cmd) end
 submissions=submissions+1
 assert(u==unit and cmd==29 and p.tx==18 and p.ty==17)
 if not defer then resolve() end
end
''')
    send = c.execute_write

    async def send_with_loss(code):
        before = c.lua.eval("submissions")
        rows = await send(code)
        if c.lua.eval("lose_reply") and c.lua.eval("submissions") > before:
            c.lua.execute("lose_reply=false")
            raise ConnectionError("lost command reply")
        return rows

    c.execute_write = send_with_loss
    ctx = make_ctx()
    app_of(ctx).game = GameState(c)
    return c.lua, lambda x=18, y=17: asyncio.run(server.unit_action(ctx, 851974, "naval_gold_raid", x, y))


@pytest.mark.parametrize("setup,effect", [
    ("", "ship:1:65543|damage:15->65"),
    ("ship=nil;improvement=5", "camp:cleared"),
    ("lethal=true", "ship:1:65543|removed"),
])
def test_raid_reports_observed_target_gold_and_last_charge(raid, setup, effect):
    lua, act = raid
    lua.execute("charges=1;" + setup)
    result = act()
    assert result.startswith("NAVAL_GOLD_RAID_CONFIRMED|unit:851974|at:18,17|"), result
    assert effect in result and "gold:120.5->465.5" in result and "charges:1->0" in result
    assert lua.eval("submissions==1 and removed==nil")
    lua.execute("turn=turn+1;moves=3;life=life-1")
    assert act().outcome["status"] == "not_submitted"
    assert lua.eval("submissions") == 1


@pytest.mark.parametrize("change", [
    'GameInfo.Units[1].UnitType="UNIT_GALLEY"', 'unit.GetID=function() return 917510 end',
    'life=0', 'charges=0', 'moves=0', 'allowed=false', 'allowed=nil', 'targets={17019}',
    'PlayersVisibility[0].IsUnitVisible=function() return false end',
    'GameInfo.Units[2].Domain="DOMAIN_LAND"', 'Map.GetPlotDistance=function() return 2 end',
    'Players[0].GetDiplomacy=function() return {IsAtWarWith=function() return false end} end',
    'change=function() ship.id=131079 end', 'change=function() charges=1 end',
])
def test_ineligible_raid_never_submits(raid, change):
    lua, act = raid
    lua.execute(change)
    assert act().outcome["status"] == "not_submitted"
    assert lua.eval("submissions") == 0


@pytest.mark.parametrize("change", [
    'gold=120.5', 'moves=1', 'charges=2', 'ship.damage=15', 'ship=nil',
    'ship.id=131079', 'unit=nil', 'turn=turn+1', 'life=0',
    'PlayersVisibility[0].IsVisible=function() return false end',
])
def test_partial_or_invalid_raid_cannot_confirm_or_replay(raid, change):
    lua, act = raid
    lua.execute("defer=true")
    assert "OUTCOME_UNKNOWN" in act()
    lua.execute("resolve();" + change)
    assert "OUTCOME_UNKNOWN" in act()
    assert lua.eval("submissions") == 1


def test_pending_camp_raid_rechecks_original_plot(raid):
    lua, act = raid
    lua.execute("ship=nil;improvement=5;defer=true")
    assert "OUTCOME_UNKNOWN" in act()
    lua.execute("resolve();improvement=5")
    assert "OUTCOME_UNKNOWN" in act()
    assert "OUTCOME_UNKNOWN" in act(20, 17)
    lua.execute("improvement=-1")
    assert "camp:cleared" in act()
    assert lua.eval("submissions") == 1


def test_lost_reply_confirms_only_once_then_new_turn_can_raid_again(raid):
    lua, act = raid
    lua.execute("lose_reply=true")
    assert "OUTCOME_UNKNOWN" in act()
    assert "charges:2->1" in act()
    assert lua.eval("submissions") == 1
    lua.execute("turn=turn+1;life=life-1;moves=3;ship.damage=0;ship.id=131079")
    assert "charges:1->0" in act()
    assert lua.eval("submissions") == 2


def test_roster_keeps_zero_raid_charges_distinct_from_unknown():
    from civ_api import narrate
    from test_unit_upgrade_hint import UpgradeHintConn

    c = UpgradeHintConn('''
allowed=false
GameInfo.Units[21]={UnitType="UNIT_HERO_SINBAD",Domain="DOMAIN_SEA"}
unit.GetActionCharges=function() return remaining end
''')
    state = GameState(c)
    for remaining in (2, 0, None):
        c.lua.globals().remaining = remaining
        units = asyncio.run(state.get_units())
        assert units[0].action_charges == remaining
        expected = str(remaining) if remaining is not None else "unknown"
        assert f"raid charges:{expected}" in narrate.narrate_units(units)
    c.lua.execute("Players[0].GetUnits=function() return {Members=function() return pairs({}) end} end")
    assert asyncio.run(state.get_units()) == []
