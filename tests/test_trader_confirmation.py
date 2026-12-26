"""Real MCP/GameState/Lua with native route records and transport simulated."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class TraderConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
capacity,allowed=2,true
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
InterfaceModeTypes={SELECTION=1,MAKE_TRADE_ROUTE=-1756334557,TELEPORT_TO_CITY=3,DIPLOMACY=4}
mode,modeChanges=InterfaceModeTypes.SELECTION,{}
UI.GetInterfaceMode=function() return mode end
UI.SetInterfaceMode=function(value) mode=value;table.insert(modeChanges,value) end
local unit=units[196608];unit.x=10;unit.y=10;unit.owner=0;unit.kind=5
UI.GetHeadSelectedUnit=function() return unit end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end,
 FindID=function(_,id) return units[id] end} end
unit.GetX=function(self) return self.x end
unit.GetY=function(self) return self.y end
unit.GetOwner=function(self) return self.owner end
unit.GetType=function(self) return self.kind end
unit.GetTrade=function()
 local none=function() return {player=-1,id=-1} end
 return {GetLastOriginTradeCityComponentID=none,GetLastDestinationTradeCityComponentID=none}
end
GameInfo.Units={[5]={MakeTradeRoute=true}}
Players[1]={IsAlive=function() return true end}
GameInfo.UnitOperations.UNITOPERATION_MAKE_TRADE_ROUTE={Hash=21}
GameInfo.UnitOperations.UNITOPERATION_TELEPORT_TO_CITY={Hash=20}
UnitOperationTypes={MAKE_TRADE_ROUTE=21,PARAM_X0='dx',PARAM_Y0='dy',PARAM_X1='ox',PARAM_Y1='oy',PARAM_X='x',PARAM_Y='y'}
function newCity(id,owner,x,y)
 local c={id=id,owner=owner,x=x,y=y,routes={}}
 c.GetID=function(self) return self.id end
 c.GetOwner=function(self) return self.owner end
 c.GetX=function(self) return self.x end
 c.GetY=function(self) return self.y end
 c.GetName=function() return 'City' end
 c.GetTrade=function(self) return {GetOutgoingRoutes=function() return self.routes end} end
 return c
end
origin=newCity(65537,0,10,10);domestic=newCity(65538,0,20,20);foreign=newCity(65539,1,30,30)
cities={origin,domestic}
function cityAt(x,y)
 for _,c in pairs({origin,domestic,foreign}) do if c.x==x and c.y==y then return c end end
end
CityManager={GetCityAt=cityAt}
Map=Map or {}
Map.GetPlot=function(x,y) return {GetIndex=function() return y*100+x end} end
PlayersVisibility={[0]={IsRevealed=function() return true end}}
Players[0].GetDiplomacy=function()return {HasMet=function() return true end} end
Game.GetTradeManager=function()return {GetTradeRoutePath=function(_,owner,oid,target,tid)
 local to=target==0 and domestic or foreign
 assert(owner==0 and origin.id==oid and to.id==tid)
 return {origin.y*100+origin.x,to.y*100+to.x}
end} end
function activeCount() return #origin.routes+#domestic.routes end
Players[0].GetCities=function() return {Members=function() return pairs(cities) end} end
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function() return capacity end,GetNumOutgoingRoutes=activeCount} end
Locale={Lookup=function(s) return s end}
UnitManager.CanStartOperation=function(u,op,visibility,params)
 assert(u.id==196608 and visibility==nil)
 return allowed and (op==20 or u.moves>0)
end
function applyTrader(op,p)
 if op==21 then
  local from,to=cityAt(p.ox,p.oy),cityAt(p.dx,p.dy)
  table.insert(from.routes,{TraderUnitPlayer=0,TraderUnitID=unit.id,OriginCityPlayer=from.owner,OriginCityID=from.id,
   DestinationCityPlayer=to.owner,DestinationCityID=to.id})
  unit.x=11;unit.y=10
 else unit.x=p.x;unit.y=p.y end
end
UnitManager.RequestOperation=function(u,op,p)
 table.insert(submissions,{op=op,params=p})
 if not deferred then applyTrader(op,p) end
 if fail_request then error('native operation entered then failed') end
end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        rows=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('native trader operation ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


@pytest.mark.parametrize('method,x,y,chooser',[
    ('make_trade_route',30,30,'MAKE_TRADE_ROUTE'),
    ('teleport_to_city',20,20,'TELEPORT_TO_CITY'),
])
def test_native_trader_operation_returns_its_chooser_to_selection(method,x,y,chooser):
    conn=TraderConn();state=GameState(conn)
    conn.lua.execute('mode=InterfaceModeTypes.'+chooser)
    result=asyncio.run(getattr(state,method)(196608,x,y))
    assert result.startswith('TRADE_ROUTE_STARTED|' if method=='make_trade_route' else 'TELEPORTED|')
    assert conn.lua.eval('mode')==1
    assert conn.lua.eval('#modeChanges')==1
    assert conn.lua.eval('#submissions')==1


def test_legacy_primary_receipt_and_optional_post_moves_have_separate_validation():
    from civ_api import parse_trader_confirmation
    main='TRADER_CONFIRMED|token|teleport|196608|0:65537->0:65538|at:20,20|routes:0/2'
    post='TRADER_POST_MOVES|token|teleport|196608|moves:0'
    assert 'moves_remaining:unknown' in parse_trader_confirmation([main],'token','teleport',196608,20,20)
    assert 'moves_remaining:0' in parse_trader_confirmation([main,post],'token','teleport',196608,20,20)
    for extra in [[post,post],[post.replace('token','other')],[post.replace('teleport','trade_route')],
                  [post.replace('196608','262144')],[post+'|extra'],[post.replace('moves:0','moves:nan')],
                  [post.replace('moves:0','moves:-1')],[post.replace('moves:0','moves:?')],
                  [post.replace('TRADER_POST_MOVES','TRADER_POST_MOVES_OTHER')]]:
        result=parse_trader_confirmation([main,*extra],'token','teleport',196608,20,20)
        assert result.startswith('TELEPORTED|') and 'moves_remaining:unknown' in result
    assert parse_trader_confirmation([main+'|moves:0'],'token','teleport',196608,20,20) is None
    assert parse_trader_confirmation([main.replace('token','other'),post],'token','teleport',196608,20,20) is None


@pytest.mark.parametrize('args',[(True,30,30),(196608,-1,30),(196608,30.5,30),('196608',30,30)])
def test_invalid_intent_never_submits_native_operation(args):
    conn=TraderConn(); state=GameState(conn)
    assert 'INVALID_TRADER_INTENT' in asyncio.run(state.make_trade_route(*args))
    assert conn.lua.eval('#submissions')==0


def test_native_capacity_full_even_if_the_city_roster_lags():
    conn=TraderConn();state=GameState(conn)
    conn.lua.execute("""
Players[0].GetTrade=function() return {
 GetNumOutgoingRoutes=function() return 2 end,GetOutgoingRouteCapacity=function() return 2 end} end
""")
    assert 'CAPACITY_FULL' in asyncio.run(state.make_trade_route(196608,30,30))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('method,x,y,expected',[
    ('make_trade_route',30,30,'TRADE_ROUTE_STARTED'),
    ('teleport_to_city',20,20,'TELEPORTED'),
])
def test_unrelated_traders_finishing_a_route_do_not_block_confirmation(method,x,y,expected):
    conn=TraderConn();state=GameState(conn)
    conn.lua.execute("""
domestic.routes[1]={TraderUnitPlayer=0,TraderUnitID=196609,OriginCityPlayer=0,OriginCityID=domestic.id,
 DestinationCityPlayer=0,DestinationCityID=origin.id}
local apply=applyTrader
function applyTrader(op,p) apply(op,p);domestic.routes={} end
""")
    assert asyncio.run(getattr(state,method)(196608,x,y)).startswith(expected+'|')
    assert conn.lua.eval('#submissions')==1


def test_sparse_city_roster_preserves_existing_route_for_the_requested_trader():
    conn=TraderConn();state=GameState(conn)
    conn.lua.execute("""
origin.routes[2]={TraderUnitPlayer=0,TraderUnitID=196608,OriginCityPlayer=0,OriginCityID=origin.id,
 DestinationCityPlayer=0,DestinationCityID=domestic.id}
""")
    assert 'TRADER_ALREADY_HAS_ROUTE' in asyncio.run(state.make_trade_route(196608,30,30))
    assert conn.lua.eval('#submissions')==0

def test_route_confirmation_binds_coordinates_endpoints_and_active_count():
    from civ_api import parse_trader_confirmation
    wire = "TRADER_CONFIRMED|token|trade_route|720906|0:65536->6:65536|at:31,28|routes:1/1"

    def parse(row):
        return parse_trader_confirmation([row], "token", "trade_route", 720906, 31, 28)

    assert "route_eligibility:confirmed_at_submission" in parse(wire)
    for original, invalid in [
        ("31,28", "32,28"), ("1/1", "0/1"), ("1/1", "unknown"),
        ("6:65536", "0:65536"), ("6:65536", "64:65536")
    ]:
        assert parse(wire.replace(original, invalid)) is None


@pytest.mark.parametrize("change", [
    "PlayersVisibility[0].IsRevealed=function() return false end",
    "Players[0].GetDiplomacy=function()return {HasMet=function()return false end}end",
    "Game.GetTradeManager=function()return {GetTradeRoutePath=function()return {} end} end",
    "Game.GetTradeManager=function()return {GetTradeRoutePath=function()return {1010,2020} end} end",
    "Game.GetTradeManager=function()return {GetTradeRoutePath=function()return {2020,3030} end} end",
])
def test_direct_request_rechecks_preview_constraints_even_if_native_start_returns_true(change):
    conn = TraderConn()
    conn.lua.execute(change)
    result = asyncio.run(GameState(conn).make_trade_route(196608,30,30))
    assert conn.lua.eval("#submissions") == 0 and "TRADE_ROUTE_STARTED" not in result


@pytest.mark.parametrize("during_check", [
    "Game.GetWinningTeam=function()return 1 end",
    "foreign.owner=2", "foreign.id=131075", "origin.id=131073", "units[196608].x=20",
    "units[196608].moves=0", "busy=true", "turn=turn+1", "capacity=0",
    "Players[0].GetDiplomacy=function() return {HasMet=function()return false end} end",
    "PlayersVisibility[0].IsRevealed=function()return false end",
    "origin.routes[1]={TraderUnitPlayer=0,TraderUnitID=196608,OriginCityPlayer=0,OriginCityID=origin.id,DestinationCityPlayer=1,DestinationCityID=foreign.id}",
    "params.dx=20;params.dy=20",
])
def test_preflight_change_does_not_submit_an_unreviewed_route(during_check):
    conn = TraderConn()
    conn.lua.execute("UnitManager.CanStartOperation=function(u,op,visibility,params) " + during_check + "; return true end")
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    assert conn.lua.eval("#submissions") == 0, result


@pytest.mark.parametrize("damage", [
    "units[196608].moves=math.huge",
    "UnitOperationTypes.MAKE_TRADE_ROUTE=false",
    "UnitOperationTypes.MAKE_TRADE_ROUTE=20",
    "UnitOperationTypes.PARAM_X1=UnitOperationTypes.PARAM_Y1",
    "Players[1]={IsAlive=function()return false end}",
])
def test_submit_must_match_operation_and_preview_domain(damage):
    conn = TraderConn()
    conn.lua.execute(damage)
    result = asyncio.run(GameState(conn).make_trade_route(196608, 30, 30))
    assert conn.lua.eval("#submissions") == 0, result


@pytest.mark.parametrize('method,x,y,setup,reason', [
    ('make_trade_route',30,30,'units[196608].moves=0','NO_MOVES'),
    ('teleport_to_city',20,20,'applyTrader(21,{ox=10,oy=10,dx=30,dy=30});units[196608].x=10','TRADER_ALREADY_HAS_ROUTE'),
])
def test_trader_refusal_reports_reason_and_read_only_recovery(method,x,y,setup,reason):
    conn=TraderConn()
    conn.lua.execute(setup)
    report=asyncio.run(getattr(GameState(conn),method)(196608,x,y))
    assert report.outcome["status"]=="not_submitted"
    assert report.outcome["data"]["reason"]==reason
    assert report.outcome["data"]["next_command"]=="trade routes"
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize("during_mode_check", [
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "allowed=false",
    "Game.GetTradeManager=function()return {GetTradeRoutePath=function()return {} end}end",
    "UnitManager.CanStartOperation=function(u,op,vis,p) p.dx=20;return true end",
])
def test_route_submission_requires_current_permission_and_path(during_mode_check):
    conn=TraderConn()
    conn.lua.execute("UI.GetInterfaceMode=function() "+during_mode_check+";return mode end")
    result=asyncio.run(GameState(conn).make_trade_route(196608,30,30))
    assert result.outcome["status"]=="not_submitted"
    assert conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("method,target,after", [
    ("make_trade_route",30,"__civmcpTraderAction=nil"),
    ("make_trade_route",30,"origin.routes[1].TraderUnitID=196609"),
    ("make_trade_route",30,"foreign.owner=2"),
    ("make_trade_route",30,"mode=InterfaceModeTypes.MAKE_TRADE_ROUTE"),
    ("make_trade_route",30,"busy=true"),
    ("teleport_to_city",20,"self.x=10;self.y=10"),
    ("teleport_to_city",20,"domestic.id=131074"),
])
def test_ancillary_reads_cannot_certify_disappeared_trader_evidence(method,target,after):
    conn=TraderConn()
    conn.lua.execute("""
local apply=applyTrader
function applyTrader(op,p)
 apply(op,p)
 units[196608].GetMovesRemaining=function(self)
  """+after+"""
  return 0
 end
end
""")
    state=GameState(conn)
    for _ in range(2):
        outcome=asyncio.run(getattr(state,method)(196608,target,target))
        assert "OUTCOME_UNKNOWN" in outcome
    assert conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("damage", [
    "local submit=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) submit(...);return false end",
    "local submit=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) submit(...);return 0 end",
    "activeCount=function() return 2 end;capacity=3",
])
def test_native_rejection_or_conflicting_route_total_is_not_success(damage):
    conn=TraderConn()
    conn.lua.execute(damage)
    state=GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.make_trade_route(196608,30,30))
    assert conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("damage", ["owner", "city", "error"])
def test_trader_receipt_requires_local_owner_native_city_and_unambiguous_success(damage):
    conn=TraderConn()
    read=conn.execute_write
    async def altered(code):
        rows=await read(code)
        if not any(r.startswith("TRADER_CONFIRMED|") for r in rows):
            return rows
        if damage=="error":
            return rows+["ERR:TRADE_READ_FAILED"]
        replacement="|1:65537->" if damage=="owner" else "|0:4294967296->"
        return [r.replace("|0:65537->",replacement) for r in rows]
    conn.execute_write=altered
    state=GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.make_trade_route(196608,30,30))
    assert conn.lua.eval("#submissions")==1
