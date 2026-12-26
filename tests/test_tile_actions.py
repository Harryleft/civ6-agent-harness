"""Tile operations through public MCP/GameState and actual generated Lua."""
from civ_api import patch_runtime
import asyncio
import pytest

from civ_api import server
from civ_api import GameState, ResultText
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class TileActionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
function rows(values,keys)
 return setmetatable(keys or {},{__call=function()
  local i=0;return function() i=i+1;return values[i] end
 end})
end
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitOperationAdded=event(),UnitOperationDeactivated=event(),UnitChargesChanged=event(),UnitRemovedFromMap=event()}
u=units[196608];u.charges=3
u.GetBuildCharges=function(self) return self.charges end
u.GetType=function() return 1 end
GameInfo.Units={[1]={UnitType='UNIT_BUILDER'}}
plot={x=19,y=17,index=77,owner=0,improvement=-1,feature=-1,route=-1,pillaged=false}
plot.GetX=function(self) return self.x end
plot.GetY=function(self) return self.y end
plot.GetIndex=function(self) return self.index end
plot.GetOwner=function(self) return self.owner end
plot.GetImprovementType=function(self) return self.improvement end
plot.IsImprovementPillaged=function(self) return self.pillaged end
plot.GetFeatureType=function(self) return self.feature end
plot.GetRouteType=function(self) return self.route end
plot.IsRoutePillaged=function() return false end
Map={GetPlot=function(x,y) if x==19 and y==17 then return plot end end}
local farm={Index=6,Hash=106,Name='LOC_IMPROVEMENT_FARM_NAME',ImprovementType='IMPROVEMENT_FARM',Buildable=true}
GameInfo.Improvements=rows({farm},{IMPROVEMENT_FARM=farm,[6]=farm})
buildCost={ImprovementType='IMPROVEMENT_FARM',UnitType='UNIT_BUILDER',ConsumesCharge=true,ValidRepairOnly=false}
GameInfo.Improvement_ValidBuildUnits=rows({buildCost})
UnitOperationTypes={PARAM_X='x',PARAM_Y='y',PARAM_IMPROVEMENT_TYPE='improvement'}
GameInfo.UnitOperations={
 UNITOPERATION_BUILD_IMPROVEMENT={Hash=31},UNITOPERATION_REPAIR={Hash=32},
 UNITOPERATION_REMOVE_FEATURE={Hash=33},UNITOPERATION_REMOVE_IMPROVEMENT={Hash=34},
 UNITOPERATION_BUILD_ROUTE={Hash=35}}
UnitManager.CanStartOperation=function(unit,op,unknown,params,check)
 assert(unknown==nil and check==true)
 assert(params.x==19 and params.y==17)
 return unit.allowed
end
function applyTile(op,params)
 Events.UnitOperationStarted.Fire(0,u.id,op)
 if op==31 then assert(params.improvement==106);plot.improvement=6;plot.pillaged=false end
 local cost=buildCost.ConsumesCharge and 1 or 0
 local before=u.charges
 u.charges=u.charges-cost
 if cost>0 then Events.UnitChargesChanged.Fire(0,u.id,u.charges,before) end
 if remove_unit and u.charges==0 then
  units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id)
  u.GetX=function() error('consumed userdata') end
  u.GetY=function() error('consumed userdata') end
  u.GetBuildCharges=function() error('consumed userdata') end
 end
 Events.UnitOperationDeactivated.Fire(0,u.id,op)
end
UnitManager.RequestOperation=function(unit,op,params)
 table.insert(submissions,{id=unit.id,op=op,params=params})
 if not deferred then applyTile(op,params) end
 if fail_request then error('native op threw after entry') end
end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        rows=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('effect applied; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


class AdjacentConstructionConn(TileActionConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER'
local tunnel={Index=8,Hash=108,ImprovementType='IMPROVEMENT_MOUNTAIN_TUNNEL',Buildable=true}
GameInfo.Improvements[tunnel.ImprovementType]=tunnel
GameInfo.Improvements_XP2={[tunnel.ImprovementType]={BuildOnAdjacentPlot=true}}
buildCost={ImprovementType=tunnel.ImprovementType,UnitType='UNIT_MILITARY_ENGINEER',
 ConsumesCharge=true,ValidRepairOnly=false}
GameInfo.Improvement_ValidBuildUnits=rows({buildCost})
GameInfo.UnitOperations.UNITOPERATION_BUILD_IMPROVEMENT_ADJACENT={Hash=36}
local function otherPlot(x,y,index)
 return setmetatable({x=x,y=y,index=index,owner=0,improvement=-1,pillaged=false},{__index=plot})
end
mountain=otherPlot(19,18,81)
otherMountain=otherPlot(20,17,82)
local farMountain=otherPlot(21,17,83)
local getActorPlot=Map.GetPlot
Map.GetPlot=function(x,y)
 if x==19 and y==18 then return mountain end
 if x==20 and y==17 then return otherMountain end
 if x==21 and y==17 then return farMountain end
 return getActorPlot(x,y)
end
Map.GetPlotDistance=function(ax,ay,x,y)
 assert(ax==19 and ay==17)
 return math.abs(x-ax)+math.abs(y-ay)
end
PlayersVisibility={[0]={IsVisible=function(_,x,y) return not hidden end}}
UnitManager.CanStartOperation=function(unit,op,unknown,params,check)
 assert(op==36 and unknown==nil and check==nil)
 assert(params.x==19 and params.y==18 and params.improvement==108)
 return unit.allowed
end
function applyTile(op,params)
 assert(op==36 and params.improvement==108)
 Events.UnitOperationStarted.Fire(0,u.id,op)
 Map.GetPlot(params.x,params.y).improvement=tunnel.Index
 local before=u.charges
 u.charges=before-1
 Events.UnitChargesChanged.Fire(0,u.id,u.charges,before)
 Events.UnitOperationDeactivated.Fire(0,u.id,op)
end
""")


def test_adjacent_improvement_lost_reply_binds_target_and_submits_once():
    conn = AdjacentConstructionConn()
    state = GameState(conn)
    ctx = make_ctx()
    app_of(ctx).game = state
    conn.lose_reply = True

    def build(x, y):
        return asyncio.run(server.unit_action(ctx, 196608, "improve", target_x=x, target_y=y,
                                              improvement="IMPROVEMENT_MOUNTAIN_TUNNEL"))

    assert "OUTCOME_UNKNOWN" in build(19, 18)
    assert state.pending_recovery_facts["action"]["next_command"] == (
        "unit improve 196608 IMPROVEMENT_MOUNTAIN_TUNNEL --x 19 --y 18"
    )
    assert "no new action submitted" in build(20, 17)
    assert state.pending_action_summary is not None
    assert conn.lua.eval("otherMountain.improvement") == -1
    assert build(19, 18) == "IMPROVED|unit:196608|at:19,18|charges:3->2"
    assert conn.lua.eval("mountain.improvement") == 8
    assert conn.lua.eval("plot.improvement") == -1
    assert conn.lua.eval("u:GetX()==19 and u:GetY()==17 and u.charges==2")
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is None


class RouteConn(TileActionConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
GameInfo.Units[1].UnitType='UNIT_MILITARY_ENGINEER'
local road={Index=9,RouteType='ROUTE_ROAD'}
local rail={Index=17,RouteType='ROUTE_RAILROAD'}
GameInfo.Routes=rows({road,rail},{ROUTE_ROAD=road,ROUTE_RAILROAD=rail,[9]=road,[17]=rail})
GameInfo.Routes_XP2=rows({{RouteType='ROUTE_ROAD',BuildWithUnitChargeCost=1},{RouteType='ROUTE_RAILROAD',BuildWithUnitChargeCost=0}})
GameInfo.Route_ResourceCosts=rows({
 {RouteType='ROUTE_RAILROAD',ResourceType='RESOURCE_IRON',BuildWithUnitCost=1},
 {RouteType='ROUTE_RAILROAD',ResourceType='RESOURCE_COAL',BuildWithUnitCost=1}})
GameInfo.Route_ValidBuildUnits=rows({{RouteType='ROUTE_ROAD',UnitType='UNIT_MILITARY_ENGINEER'},{RouteType='ROUTE_RAILROAD',UnitType='UNIT_MILITARY_ENGINEER'}})
GameInfo.Resources={RESOURCE_IRON={Index=81},RESOURCE_COAL={Index=82}}
stock={[81]=5,[82]=5};routeTarget=17
Players[0].GetResources=function() return {GetResourceAmount=function(self,id) return stock[id] end} end
function applyTile(op,params)
 assert(op==35)
 Events.UnitOperationStarted.Fire(0,u.id,op)
 plot.route=routeTarget
 local before=u.charges
 if routeTarget==17 then stock[81]=stock[81]-1;stock[82]=stock[82]-1
 else u.charges=u.charges-1;Events.UnitChargesChanged.Fire(0,u.id,u.charges,before) end
 if remove_unit and u.charges==0 then
  units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id)
  u.GetX=function() error('consumed userdata') end
  u.GetY=function() error('consumed userdata') end
  u.GetBuildCharges=function() error('consumed userdata') end
 end
 Events.UnitOperationDeactivated.Fire(0,u.id,op)
end
''')


@pytest.mark.parametrize('method,args,setup,label',[
    ('improve_tile',(196608,'IMPROVEMENT_FARM'),'plot.improvement=6','ALREADY_IMPROVED'),
    ('repair_improvement',(196608,),'plot.improvement=6','ALREADY_REPAIRED'),
    ('remove_feature',(196608,),'','ALREADY_REMOVED_FEATURE'),
    ('remove_improvement',(196608,),'','ALREADY_REMOVED_IMPROVEMENT'),
])
def test_already_satisfied_tile_goal_does_not_consume_charges(method,args,setup,label):
    conn=TileActionConn();state=GameState(conn);conn.lua.execute('u.allowed=false;'+setup)
    result = asyncio.run(getattr(state,method)(*args))
    assert result.startswith(label+'|')
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval('#submissions')==0
    assert conn.lua.eval('u.charges')==3


@pytest.mark.parametrize('setup',[
    'u.charges=2',
    'plot.improvement=6;u.charges=2;u.id=262144',
    'plot.improvement=6;u.charges=2;plot.index=99',
    'plot.improvement=6;u.charges=2;plot.owner=1',
    'plot.improvement=6;u.charges=2;plot.pillaged=true',
    'plot.improvement=6;u.charges=2;busy=true',
])
def test_partial_or_wrong_identity_evidence_cannot_confirm_improvement(setup):
    conn=TileActionConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM'))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,u.id,31);'+setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM'))
    assert conn.lua.eval('#submissions')==1


def test_consumed_builder_needs_matching_charge_and_removal_events():
    conn=TileActionConn();state=GameState(conn);conn.lua.execute('deferred=true;u.charges=1')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM'))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,u.id,31);plot.improvement=6;units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM'))
    conn.lua.execute('Events.UnitChargesChanged.Fire(0,u.id,0,1)')
    assert asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM')).startswith('IMPROVED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('target,effect',[
    (9,'plot.route=9'),
    (17,'plot.route=17;stock[81]=4'),
    (17,'stock[81]=4;stock[82]=4'),
    (17,'plot.route=9;stock[81]=4;stock[82]=4'),
])
def test_route_partial_target_charge_or_resource_effect_remains_unknown(target,effect):
    conn=RouteConn();state=GameState(conn);conn.lua.execute(f'deferred=true;routeTarget={target}')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.build_route(196608))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,u.id,35);'+effect)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.build_route(196608))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('setup',[
    'u.allowed=false','u.allowed=nil','UnitManager.CanStartOperation=nil',
    'UnitManager.CanStartOperation=function() error("unavailable") end',
    'UnitManager.RequestOperation=nil','Events.UnitRemovedFromMap=nil',
    'u.id=262144','u.GetBuildCharges=nil','buildCost.ConsumesCharge=nil',
    'buildCost.ValidRepairOnly=true','busy=true','busy=nil',
])
def test_improvement_preflight_is_strict_and_never_attempts_unknown_eligibility(setup):
    conn=TileActionConn();state=GameState(conn);conn.lua.execute(setup)
    assert 'TILE_ACTION_REFUSED' in asyncio.run(state.improve_tile(196608,'IMPROVEMENT_FARM'))
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


def test_repair_plot_change_alone_cannot_supply_operation_completion():
    conn=TileActionConn();state=GameState(conn);conn.lua.execute('plot.improvement=6;plot.pillaged=true;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.repair_improvement(196608))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,u.id,32);plot.pillaged=false')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.repair_improvement(196608))
    conn.lua.execute('Events.UnitOperationDeactivated.Fire(0,u.id,32)')
    assert asyncio.run(state.repair_improvement(196608)).startswith('REPAIRED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize("slot,index,confirmed", [(0, 6, True), (31, 7, False)])
def test_queued_construction_is_bound_to_native_operation_index(slot, index, confirmed):
    conn = TileActionConn()
    conn.lua.execute(f"""
GameInfo.UnitOperations.UNITOPERATION_BUILD_IMPROVEMENT.Index=6
function applyTile(op,params)
 Events.UnitOperationAdded.Fire(0,u.id,{slot},{index})
 plot.improvement=6;u.charges=2
end
""")
    result = asyncio.run(GameState(conn).improve_tile(196608, "IMPROVEMENT_FARM"))
    assert result.outcome["status"] == ("confirmed" if confirmed else "unknown")
    assert conn.lua.eval("#submissions") == 1


def test_turn_status_keeps_visible_popup_guidance_for_deferred_construction(monkeypatch):
    from unittest.mock import AsyncMock

    conn = TileActionConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.improve_tile(196608, "IMPROVEMENT_FARM"))
    native = ResultText("information: NaturalWonderPopup", kind="query", status="observed",
                        data={"submitted": False, "next_command": "popup dismiss"})
    monkeypatch.setattr(state._turn_progress, "get_status", AsyncMock(return_value=native))
    status = asyncio.run(state.get_turn_status())
    assert status.outcome["data"]["next_command"] == "popup dismiss"
    assert state.pending_action_summary
    conn.lua.execute("applyTile(submissions[1].op,submissions[1].params)")
    assert asyncio.run(state.improve_tile(196608, "IMPROVEMENT_FARM")).endswith("charges:3->2")
    assert conn.lua.eval("#submissions") == 1


def test_refusal_includes_native_solar_alternative_despite_static_flag():
    conn = TileActionConn()
    conn.lua.execute("""
local solar={Index=7,Hash=107,ImprovementType='IMPROVEMENT_SOLAR_FARM',Buildable=false}
GameInfo.Improvements=rows({GameInfo.Improvements[6],solar},GameInfo.Improvements)
UnitManager.CanStartOperation=function(_,op,_,params)
 return op==31 and params.improvement==107
end
""")
    result = asyncio.run(GameState(conn).improve_tile(196608, "IMPROVEMENT_FARM"))
    assert "can build here: IMPROVEMENT_SOLAR_FARM" in result
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("pillage", ["true", "nil", "1", '"false"', "error('unknown')"])
def test_railroad_requires_observed_unpillaged_route(pillage):
    conn = RouteConn()
    body = pillage if pillage.startswith("error") else "return " + pillage
    conn.lua.execute("plot.IsRoutePillaged=function() " + body + " end")
    state = GameState(conn)
    result = asyncio.run(state.build_route(196608))
    assert result.outcome["status"] == "unknown"
    assert state.pending_action_summary
    assert conn.lua.eval("plot.route") == 17
    assert conn.lua.eval("u.charges") == 3
    assert conn.lua.eval("stock[81]==4 and stock[82]==4")
    conn.lua.execute("plot.IsRoutePillaged=function() return false end")
    assert asyncio.run(state.build_route(196608)).startswith("ROUTE_BUILT|")
    assert state.pending_action_summary is None
    assert conn.lua.eval("#submissions") == 1
