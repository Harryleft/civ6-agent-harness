"""Public MCP/GameState with real Lua and a simulated native city purchase API."""
from civ_api import patch_runtime
import asyncio
import inspect

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class TileConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
Game.IsAllowStrategicCommands=function()return true end
balance, cost, eligible, commandAllowed = 120.5, 35.25, true, true
city = {id=65537, owner=0, x=10, y=10}
city.GetID=function(self) return self.id end
city.GetOwner=function(self) return self.owner end
city.GetX=function(self) return self.x end
city.GetY=function(self) return self.y end
city.GetGold=function() return {GetPlotPurchaseCost=function() return cost end} end
plots={}
for _,x in ipairs({11,12}) do
 local p={x=x,y=10,index=x,owner=-1,purchaseCity=nil}
 p.GetX=function(self) return self.x end
 p.GetY=function(self) return self.y end
 p.GetIndex=function(self) return self.index end
 p.GetOwner=function(self) return self.owner end
 plots[x]=p
end
Map={GetPlot=function(x,y) if y==10 then return plots[x] end end,
 GetPlotByIndex=function(index) return plots[index] end}
Cities={GetPlotPurchaseCity=function(plot) return plot.purchaseCity end}
Players[0].GetTreasury=function() return {GetGoldBalance=function() return balance end} end
CityCommandTypes={PURCHASE=1,PARAM_PLOT_PURCHASE='plot',PARAM_X='x',PARAM_Y='y'}
CityCommandResults={PLOTS='plots'}
function applyPurchase(x)
 balance=balance-cost;plots[x].owner=0;plots[x].purchaseCity=city
end
CityManager={
 GetCity=function(owner,id) if id==city.id%65536 then return city end end,
 GetCommandTargets=function(c,command,params) return {plots=eligible and {11,12} or {}} end,
 CanStartCommand=function(c,command,params)
  assert(c==city and command==1 and params.plot==1 and params.y==10)
  return commandAllowed
 end,
 RequestCommand=function(c,command,params)
  assert(c==city and command==1 and params.plot==1 and params.y==10)
  table.insert(submissions,params.x)
  if not deferred then applyPurchase(params.x) end
  if fail_request then error('native purchase threw after entry') end
 end,
}
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('purchase ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('method,args', [
    ('set_research', ('TECH_POTTERY',)), ('set_civic', ('CIVIC_CODE_OF_LAWS',)),
    ('appoint_governor', ('GOVERNOR_THE_BUILDER',)), ('assign_governor', ('GOVERNOR_THE_BUILDER',65537)),
    ('promote_governor', ('GOVERNOR_THE_BUILDER','PROMOTION')), ('promote_unit',(196608,'PROMOTION')),
    ('choose_pantheon',('BELIEF',)), ('found_religion',('RELIGION', 'BELIEF1','BELIEF2')),
    ('change_government',('GOVERNMENT',)), ('choose_dedication',(1,)),
    ('upgrade_unit',(196608,)), ('automate_explore',(196608,)), ('heal_unit',(196608,)),
    ('alert_unit',(196608,)), ('sleep_unit',(196608,)), ('delete_unit',(196608,)),
    ('improve_tile',(196608,'IMPROVEMENT_FARM')), ('remove_feature',(196608,)),
    ('repair_improvement',(196608,)), ('remove_improvement',(196608,)), ('build_route',(196608,)),
    ('recruit_great_person',(1,)), ('patronize_great_person',(1,)), ('reject_great_person',(1,)),
    ('activate_great_person',(196608,)), ('spread_religion',(196608,)),
    ('spy_travel',(196608,11,10)), ('spy_mission',(196608,'MISSION',11,10)), ('spy_escape',(196608,'DISTRICT')),
    ('make_trade_route',(196608,11,10)), ('teleport_to_city',(196608,11,10)),
    ('purchase_item',(65537,'UNIT','UNIT_WARRIOR')), ('purchase_tile',(65537,12,10)),
    ('set_policies',({0:'POLICY'},)), ('resolve_city_capture',(65537,'keep')),
    ('send_diplomatic_action',(1,'DENOUNCE')), ('form_alliance',(1,'ALLIANCE')), ('propose_peace',(1,)),
    ('respond_to_deal',(1,True)), ('diplomacy_respond',(1,'CHOICE')),
    ('negotiate_incoming_trade',(1,'fingerprint')), ('propose_trade',(1,[],[])), ('test_trade',(1,[],[])),
    ('open_world_congress',()), ('queue_wc_votes',([],)), ('vote_world_congress',(1,0,0,1)), ('submit_congress',()),
    ('execute_lua',('error("must not dispatch")',)), ('kill_game',()), ('launch_game',()),
    ('load_save',(1,)), ('load_game_save',('save',)), ('reload_game_save',('save',)),
    ('set_city_focus',(65537,'food')), ('set_city_production',(65537,'UNIT','UNIT_WARRIOR')),
    ('skip_unit',(196608,)), ('move_unit',(196608,11,10)), ('send_envoy',(3,)),
    ('end_turn',()), ('save_game',('blocked_purchase',)),
])
def test_pending_purchase_blocks_direct_game_state_mutations(method, args):
    conn = TileConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    inspect.signature(getattr(state,method)).bind(*args)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_tile(65537,11,10))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(getattr(state,method)(*args))
    assert conn.lua.eval('#submissions') == 1
    assert asyncio.run(state.get_game_identity()) == ('sumeria',719665280)


@pytest.mark.parametrize('effect', [
    '', 'balance=85.25', 'applyPurchase(12)', 'applyPurchase(11);balance=85',
    'applyPurchase(11);plots[11].purchaseCity=nil',
    'applyPurchase(11);plots[11].purchaseCity={GetID=function() return 65538 end}',
    'applyPurchase(11);city.owner=1', 'applyPurchase(11);city.id=131073',
    'applyPurchase(11);city.x=12', 'applyPurchase(11);plots[11].index=99',
    'applyPurchase(11);busy=true', 'applyPurchase(11);busy=nil',
    'applyPurchase(11);__civmcpTilePurchase=nil',
    'applyPurchase(11);__civmcpTilePurchase.token="other"',
    'applyPurchase(11);__civmcpTilePurchase.returned=false',
])
def test_partial_wrong_target_or_missing_native_evidence_stays_pending(effect):
    conn = TileConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_tile(65537,11,10))
    conn.lua.execute(effect)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.purchase_tile(65537,11,10))
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_kind == 'purchase_tile'


@pytest.mark.parametrize('args', [(True,11,10),(65537,11.5,10),(65537,-1,10),('65537',11,10)])
def test_invalid_purchase_intent_does_not_reach_native_command(args):
    conn = TileConn(); state = GameState(conn)
    assert 'INVALID_TILE_PURCHASE' in asyncio.run(state.purchase_tile(*args))
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize("change", [
    "busy=true", "Game.GetWinningTeam=function()return 0 end",
    "Players[0].IsAlive=function()return false end",
    "city.owner=3", "city.id=131073", "city.x=9", "plots[11].owner=2",
    "plots[11].index=18", "plots[11].x=12", "eligible=false",
    "balance=2", "cost=150",
])
def test_tile_purchase_never_uses_stale_permission(change):
    conn = TileConn()
    conn.lua.execute("""
    local checks=0
    CityManager.CanStartCommand=function()
        checks=checks+1
        if checks==2 then """ + change + """ end
        return true
    end
    """)
    game = GameState(conn)
    result = asyncio.run(game.purchase_tile(65537, 11, 10))
    assert "TILE_PURCHASE_REFUSED" in result and game.pending_action_summary is None
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("setup", [
    "CityManager.GetCommandTargets=function()return {plots={[1]=12,[3]=11}}end",
    "CityManager.GetCommandTargets=function()return {plots={11,11}}end",
    "CityManager.GetCommandTargets=function()return {plots={11,1.5}}end",
    "CityCommandTypes.PARAM_X=CityCommandTypes.PARAM_Y",
    "plots[11].index=12",
])
def test_native_tile_command_needs_unambiguous_target_and_arguments(setup):
    conn = TileConn()
    conn.lua.execute("CityManager.CanStartCommand=function()return true end;" + setup)
    result = asyncio.run(GameState(conn).purchase_tile(65537, 11, 10))
    assert "TILE_PURCHASE_REFUSED" in result and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("result", ["0", "'failed'"])
def test_unexpected_command_reply_does_not_certify_purchase_or_retry(result):
    conn = TileConn()
    conn.lua.execute("local send=CityManager.RequestCommand; CityManager.RequestCommand=function(...) send(...);return " + result + " end")
    game = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(game.purchase_tile(65537, 11, 10))
    assert game.pending_action_kind == "purchase_tile" and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("effect", [
    "plots[11].x=12", "plots[11].y=8",
    "Players[0].GetTreasury=function()return {GetGoldBalance=function()busy=true;return balance end}end",
])
def test_tile_readback_cannot_confirm_a_changed_location_or_busy_core(effect):
    conn = TileConn()
    conn.lua.execute("local send=CityManager.RequestCommand; CityManager.RequestCommand=function(...) send(...);" + effect + " end")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.purchase_tile(65537, 11, 10))
    assert game.pending_action_summary and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change,reason,command", [
    ("eligible=false", "PLOT_NOT_PURCHASABLE", "city tiles 65537"),
    ("city.id=131073", "CITY_ID_CHANGED", "city list"),
    ("plots[11].owner=0", "PLOT_ALREADY_OWNED", "city tiles 65537"),
    ("plots[11]=nil", "PLOT_UNAVAILABLE", "city tiles 65537"),
    ("balance=1", "INSUFFICIENT_GOLD", "city tiles 65537"),
    ("cost=nil", "COST_UNAVAILABLE", "city tiles 65537"),
    ("balance=nil", "BALANCE_UNAVAILABLE", "state overview"),
])
def test_tile_refusal_explains_what_the_buyer_can_check(change, reason, command):
    conn = TileConn()
    conn.lua.execute(change)
    response = asyncio.run(GameState(conn).purchase_tile(65537, 11, 10))
    assert response.outcome["status"] == "not_submitted"
    assert response.outcome["data"]["reason"] == reason
    assert response.outcome["data"]["next_command"] == command
    assert "stack traceback" not in response and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "Players[0].IsTurnActive=function()return false end",
    "GameConfiguration.IsPaused=function()return true end",
    "Game.IsAllowStrategicCommands=function()return false end",
    "params.x=12",
    "params.plot=0",
    "params.extra=12",
    "CityCommandTypes.PURCHASE=2",
    "CityCommandTypes.PARAM_X='other'",
])
def test_command_cannot_redirect_verified_purchase_or_outlive_its_turn(change):
    conn = TileConn()
    conn.lua.execute("""
local checks=0
CityManager.CanStartCommand=function(c,op,params)
 checks=checks+1
 if checks==2 then """+change+""" end
 return true
end
""")
    result = asyncio.run(GameState(conn).purchase_tile(65537, 11, 10))
    assert result.outcome["status"]=="not_submitted", result
    assert conn.lua.eval("#submissions")==0 and conn.lua.eval("balance")==120.5


@pytest.mark.parametrize("effect", [
    "plots[11].owner=1",
    "plots[11].purchaseCity=nil",
    "city.id=131073",
    "__civmcpTilePurchase=nil",
    "Map.GetPlotByIndex=function(i)return plots[12] end",
])
def test_late_change_in_purchase_witness_cannot_confirm_ownership(effect):
    conn = TileConn()
    conn.lua.execute("""
local send=CityManager.RequestCommand
CityManager.RequestCommand=function(...)
 send(...)
 Players[0].GetTreasury=function()return {GetGoldBalance=function()
 """+effect+"""
 return balance end} end
end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.purchase_tile(65537, 11, 10))
    assert conn.lua.eval("#submissions")==1


def test_tile_readback_rejects_error_beside_success():
    conn = TileConn()
    native = conn.execute_write
    async def ambiguous(code):
        lines = await native(code)
        if any(line.startswith("TILE_PURCHASE_CONFIRMED|") for line in lines):
            lines.append("ERR:PURCHASE_OBSERVATION_FAILED")
        return lines
    conn.execute_write = ambiguous
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.purchase_tile(65537, 11, 10))
    assert game.pending_action_blocks_mutations and conn.lua.eval("#submissions")==1
