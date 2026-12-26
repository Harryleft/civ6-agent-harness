"""Explicit pillaging through GameState and an in-memory native Lua 5.1 engine."""
import asyncio
import pytest

from test_unit_readiness import ReadyConn
from civ_api import GameState, patch_runtime


class PillageConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
units[196608].x=19;units[196608].y=17
units[196608].GetType=function() return 1 end
units[196608].GetX=function(self) return self.x end
units[196608].GetY=function(self) return self.y end
GameInfo.UnitOperations.UNITOPERATION_PILLAGE={Hash=13}
UnitOperationTypes.PILLAGE=13
pillage_allowed=true;at_war=true;plot_owner=1;improvement=4;improvement_pillaged=false
district_type=-1;district_pillaged=false;buildings={};pillage_layer='improvement'
plot={GetIndex=function() return 77 end,GetOwner=function() return plot_owner end,
 GetX=function() return 19 end,GetY=function() return 17 end,
 GetImprovementType=function() return improvement end,
 IsImprovementPillaged=function() return improvement_pillaged end,
 GetDistrictType=function() return district_type end}
Map={GetPlot=function(x,y) if x==19 and y==17 then return plot end end}
city={GetID=function() return 65539 end,GetOwner=function() return plot_owner end,
 GetDistricts=function() return {IsPillaged=function() return district_pillaged end} end,
 GetBuildings=function() return {
   GetBuildingsAtLocation=function() local ids={};for id in pairs(buildings) do table.insert(ids,id) end;table.sort(ids);return ids end,
   IsPillaged=function(_,id) return buildings[id] end} end}
Cities={GetPlotPurchaseCity=function() return city end}
Players[0].GetDiplomacy=function() return {IsAtWarWith=function() return at_war end} end
UnitManager.CanStartOperation=function(u,op,parameters,visible,results)
 if op~=13 or visible~=false or results~=true then error('strict pillage eligibility required') end
 if pillage_allowed==nil then return nil end
 return pillage_allowed and u.moves>=3
end
UnitManager.RequestOperation=function(u,op)
 table.insert(submissions,{id=u:GetID(),op=op})
 if fail_request then error('native failure after entry') end
 if not deferred then
   u.moves=0
   if pillage_layer=='improvement' then improvement_pillaged=true
   elseif pillage_layer=='district' then district_pillaged=true
   elseif type(pillage_layer)=='number' then buildings[pillage_layer]=true end
 end
end
''')


@pytest.mark.parametrize('setup', [
    'plot_owner=0', 'plot_owner=-1', 'at_war=false', 'at_war=nil',
    'pillage_allowed=false', 'pillage_allowed=nil', 'busy=true', 'busy=nil',
    'units[196608].moves=2',
    'UnitManager.CanStartOperation=nil', 'UnitManager.RequestOperation=nil',
    'UnitManager.CanStartOperation=function() error("unknown") end',
    'GameInfo.UnitOperations.UNITOPERATION_PILLAGE=nil', 'UnitOperationTypes.PILLAGE=99',
    'improvement=-1', 'improvement_pillaged=nil',
    'improvement=-1;district_type=2;Cities.GetPlotPurchaseCity=function() return nil end',
    'improvement=-1;district_type=2;city.GetBuildings=function() return nil end',
    'improvement=-1;district_type=2;buildings[9]=false;district_pillaged=nil',
    'district_type=2;improvement_pillaged=nil',
    'improvement=-1;district_type=2;city.GetBuildings=function() return {GetBuildingsAtLocation=function() return {9} end,IsPillaged=function() return nil end} end',
])
def test_illegal_or_unreadable_pillage_has_zero_submissions(setup):
    conn = PillageConn()
    conn.lua.execute(setup)
    state = GameState(conn)
    assert 'PILLAGE_REFUSED' in asyncio.run(state.pillage_unit(196608))
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('tamper', [
    'seed=99', 'turn=42', 'units[196608].x=20', 'units[196608].id=262144',
    'plot_owner=2', 'improvement=5', 'busy=true', 'busy=nil',
    'Cities.GetPlotPurchaseCity=function() return nil end',
    '__civmcpPillageRequest.token="another"',
])
def test_unknown_pillage_cannot_confirm_in_different_scope_or_target(tamper, monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, 'ACTION_CONFIRM_TIMEOUT', .005)
    conn = PillageConn()
    conn.lua.execute('deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.pillage_unit(196608))
    conn.lua.execute('improvement_pillaged=true;' + tamper)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.pillage_unit(196608))
    assert state.pending_action_summary
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.fortify_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('no_unconfirmed_checkpoint'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    assert conn.lua.eval('#submissions') == 1


def test_native_failure_after_entry_preserves_owned_attempt_until_damage_is_observed(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, 'ACTION_CONFIRM_TIMEOUT', .005)
    conn = PillageConn()
    conn.lua.execute('fail_request=true;addUnit(65537,true,0,0)')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.pillage_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.pillage_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.skip_unit(65537))
    conn.lua.execute('fail_request=false;improvement_pillaged=true')
    assert (asyncio.run(state.confirm_pending_action())).startswith('PILLAGED')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("change", [
    "improvement=5", "improvement_pillaged=true", "plot_owner=2",
    "units[196608].x=20", "units[196608].id=262144",
    "units[196608].GetType=function() return 2 end", "units[196608].GetOwner=function()return 1 end",
    "units[196608]=nil;addUnit(262144,true,0,0)",
    "turn=turn+1", "seed=seed+1", "busy=true", "at_war=false", "at_war=nil",
])
def test_pillage_rechecks_target_after_native_eligibility(change, monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = PillageConn()
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
local calls=0
UnitManager.CanStartOperation=function(...)
 calls=calls+1
 if calls==2 then CHANGE end
 return check(...)
end
""".replace('CHANGE', change))
    state = GameState(conn)
    result = asyncio.run(state.pillage_unit(196608))
    assert conn.lua.eval("#submissions") == 0, result
    assert "PILLAGE_REFUSED" in result
    assert result.outcome["status"] == "not_submitted"
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'turn=42', 'seed=99', 'busy=true',
    'units[196608].id=262144',
    'units[196608].x=20',
    'units[196608].GetOwner=function() return 1 end',
    'units[196608]=nil',
    'units[196608].GetType=function() return 72 end',
])
def test_damage_read_cannot_confirm_after_actor_or_scope_changes(change, monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = PillageConn()
    conn.lua.execute('deferred=true')
    game = GameState(conn)
    submitted = asyncio.run(game.pillage_unit(196608))
    assert submitted.outcome['status'] == 'unknown'
    conn.lua.execute('plot.IsImprovementPillaged=function() ' + change + ';return true end')
    result = asyncio.run(game.confirm_pending_action(wait=False))
    assert result.outcome['status'] == 'unknown', result
    assert game.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('layer', ['improvement', 'district', 'building'])
def test_pillage_confirms_exact_damage_layer_without_consuming_actor_or_claiming_yields(layer):
    conn = PillageConn()
    if layer == 'district':
        conn.lua.execute("improvement=-1;district_type=2;pillage_layer='district'")
    elif layer == 'building':
        conn.lua.execute('improvement=-1;district_type=2;buildings[9]=false;pillage_layer=9')
    game = GameState(conn)
    result = asyncio.run(game.pillage_unit(196608))
    assert result.outcome['status'] == 'confirmed'
    assert f'damaged:{layer}:' in result and 'yields not measured' in result
    assert game.pending_action_summary is None
    assert conn.lua.eval('#submissions==1 and units[196608]:GetType()==1 and units[196608].moves==0')


@pytest.mark.parametrize('change', [
    'units[196608].GetType=function()return 2 end',
    'units[196608].x=20',
])
def test_final_pillage_target_getter_cannot_rebind_actor(change, monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = PillageConn()
    conn.lua.execute("""
local read=plot.IsImprovementPillaged
local calls=0
plot.IsImprovementPillaged=function(...)
 calls=calls+1
 local damaged=read(...)
 if calls==4 then CHANGE end
 return damaged
end
""".replace('CHANGE', change))
    state = GameState(conn)
    result = asyncio.run(state.pillage_unit(196608))
    assert result.outcome['status'] == 'not_submitted', result
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
