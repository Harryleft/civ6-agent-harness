"""Trade candidate queries through GameState and the native Lua boundary."""
import asyncio
import json

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState


def frame(*rows):
    return ["TRADE_DESTINATIONS_JSON|" + json.dumps({"schema_version": 1, "rows": list(rows)})]


class TradeConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
me=0; moves=2; awake=1; activity=1; outgoing=0; capacity=1; writes=0
met={[1]=true}; revealed={['20,20']=true,['21,20']=true}
allowed={['20,20']=true,['21,20']=true,['40,40']=true,['60,60']=true}
paths={['20,20']={1,2},['21,20']={1,3},['40,40']={1,4},['60,60']={1,5}}
checks={}; enriched={}
Map={GetPlot=function(x,y)
 local ids={['10,10']=1,['20,20']=2,['21,20']=3,['40,40']=4,['60,60']=5}
 return {GetIndex=function() return ids[x..','..y] end}
end}
function city(owner,id,name,x,y)
 return {GetOwner=function() return owner end,GetID=function() return id end,
 GetName=function() enriched[name]=true; return name end,
 GetX=function() return x end,GetY=function() return y end,
 GetTrade=function() return {HasActiveTradingPost=function() return false end,
 GetOutgoingRoutes=function() return routes or {} end} end,
 GetReligion=function() return {GetMajorityReligion=function() return -1 end} end}
end
origin=city(0,10,'Uruk',10,10)
known=city(1,20,'Known',20,20); unreachable=city(1,21,'Unreachable',21,20)
unseen=city(1,40,'Unseen',40,40); unmet=city(2,60,'Unmet',60,60)
cities={[0]={origin},[1]={known,unreachable,unseen},[2]={unmet}}
function player(id)
 return {IsAlive=function() return cities[id]~=nil end,
 GetCities=function() return {Members=function() return pairs(cities[id] or {}) end} end,
 GetDiplomacy=function() return {HasMet=function(_,other) return met[other] or false end,IsAtWarWith=function() return false end} end,
 GetTrade=function() return {GetNumOutgoingRoutes=function() return outgoing end,GetOutgoingRouteCapacity=function() return capacity end} end,
 GetInfluence=function() return {CanReceiveInfluence=function() return false end} end}
end
Players=setmetatable({},{__index=function(_,id) return player(id) end})
PlayersVisibility={[0]={IsRevealed=function(_,x,y) return revealed[x..','..y] or false end}}
PlayerConfigurations=setmetatable({},{__index=function(_,id) return {GetCivilizationShortDescription=function() return 'Civ'..id end} end})
unit={GetID=function()return 65541 end,GetX=function() return 10 end,GetY=function() return 10 end,GetOwner=function() return 0 end,
 GetType=function() return 1 end,GetMovesRemaining=function() return moves end}
unit.GetTrade=function()
 local none=function() return {player=-1,id=-1} end
 return {GetLastOriginTradeCityComponentID=none,GetLastDestinationTradeCityComponentID=none}
end
ActivityTypes={ACTIVITY_AWAKE=awake}
UnitOperationTypes={PARAM_X0='dx',PARAM_Y0='dy',PARAM_X1='ox',PARAM_Y1='oy'}
UnitManager={GetUnit=function() return unit end,GetActivityType=function() return activity end,
 CanStartOperation=function(_,_,_,p,visibilityOnly)
   local key=p.dx..','..p.dy; checks[key]=true
   return moves>0 and outgoing<capacity and allowed[key] or false
 end,
 RequestOperation=function() writes=writes+1; error('query wrote native state') end}
tradeManager={GetTradeRoutePath=function(_,_,_,owner,id)
 for _,c in pairs(cities[owner]) do if c:GetID()==id then return paths[c:GetX()..','..c:GetY()] end end end}
Game={GetCurrentGameTurn=function() return 20 end,GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,GetTradeManager=function() return tradeManager end,
 GetQuestsManager=function() return {} end}
GameInfo={Units={[1]={MakeTradeRoute=true}},UnitOperations={UNITOPERATION_MAKE_TRADE_ROUTE={Hash=100}},Quests={}}
CityManager={GetCityAt=function() return origin end}
Locale={Lookup=function(s) return s end}
''')

    async def execute_write(self, code):
        self.rows.clear()
        self.lua.execute(code)
        return [row for row in self.rows if row != '---END---']

    async def execute_read(self, code):
        raise AssertionError('Trade route candidates use the native InGame context')

    def query(self):
        return asyncio.run(GameState(self).get_trade_destinations(5))


def test_only_met_revealed_native_legal_reachable_cities_are_enriched():
    conn = TradeConn()
    conn.lua.execute("paths['21,20']={}")
    destinations = conn.query()
    assert [d.city_name for d in destinations] == ['Known']
    assert (destinations[0].x, destinations[0].y) == (20, 20)
    assert conn.lua.eval("checks['40,40']") is None
    assert conn.lua.eval("checks['60,60']") is None
    assert conn.lua.eval('enriched.Unseen') is None
    assert conn.lua.eval('enriched.Unmet') is None
    assert conn.lua.eval('enriched.Unreachable') is None
    assert conn.lua.eval('moves') == 2
    assert conn.lua.eval('writes') == 0


@pytest.mark.parametrize('native_state, reason', [
    ('moves=0', 'no moves'),
    ('capacity=2;outgoing=1;routes={{TraderUnitPlayer=0,TraderUnitID=65541,OriginCityPlayer=0,OriginCityID=10,DestinationCityPlayer=1,DestinationCityID=20}}', 'already has a trade route'),
    ('outgoing=1', 'capacity'),
    ('CityManager.GetCityAt=function() return nil end', 'own city'),
    ('GameInfo.Units[1].MakeTradeRoute=false', 'not a trader'),
])
def test_unavailable_trader_explains_native_precondition_without_candidates(native_state, reason):
    conn = TradeConn()
    conn.lua.execute(native_state)
    with pytest.raises(ValueError, match='TRADE_DESTINATIONS_UNAVAILABLE.*' + reason):
        conn.query()
    assert conn.lua.eval('next(enriched)') is None
    assert conn.lua.eval('next(checks)') is None
    assert conn.lua.eval('writes') == 0


@pytest.mark.parametrize('native_failure', [
    'PlayersVisibility=nil',
    'PlayersVisibility[0].IsRevealed=function() return nil end',
    'PlayersVisibility[0].IsRevealed=function() error("native read failed") end',
    'Players[0]=player(0); Players[0].GetDiplomacy=nil',
    'met[1]=nil; Players[0]=player(0); Players[0].GetDiplomacy=function() return {HasMet=function() return nil end} end',
    'UnitManager.CanStartOperation=function() error("native eligibility failed") end',
    'UnitManager.CanStartOperation=function() return nil end',
    'tradeManager.GetTradeRoutePath=function() error("native path failed") end',
    'tradeManager.GetTradeRoutePath=function() return "invalid" end',
    'moves=nil',
    'GameInfo.UnitOperations.UNITOPERATION_MAKE_TRADE_ROUTE=nil',
])
def test_unreadable_native_candidate_facts_remain_unknown_not_empty(native_failure):
    conn = TradeConn()
    conn.lua.execute(native_failure)
    with pytest.raises(ValueError, match='TRADE_DESTINATIONS_UNKNOWN'):
        conn.query()
    assert conn.lua.eval('writes') == 0


def test_held_idle_trader_can_preview_a_natively_authorized_route():
    conn = TradeConn()
    conn.lua.execute("activity=2")
    assert any(d.city_name == "Known" for d in conn.query())
    assert conn.lua.eval("writes") == 0


@pytest.mark.parametrize('response', [
    [], ['WARN:CANNOT_START|All rejected'], frame(['TDEST_STATUS', 'AVAILABLE', '', 1, 5]),
    frame(['TDEST_STATUS', 'EMPTY', '', 0, 5], ['TDEST', 'Known', 'Civ1', '20,20', False]),
    frame(['TDEST_STATUS', 'AVAILABLE', '', 1, 5], ['TDEST', 'Known', 'Civ1', 'bad coordinates', False]),
    frame(['TDEST_STATUS', 'EMPTY', '', 0, 5], ['TDEST_STATUS', 'AVAILABLE', '', 1, 5]),
    frame(['TDEST', 'Known', 'Civ1', '20,20', False, False, False, False, 0, '', 0, '', '', '']),
    frame(['TDEST_STATUS', 'AVAILABLE', '', 1, 5], ['TDEST', 'Known', 'Civ1', '20,20', False]),
])
def test_incomplete_or_conflicting_query_receipt_is_not_a_legal_empty_list(response):
    from test_game_state import FakeConn

    with pytest.raises(ValueError, match='TRADE_DESTINATIONS_UNKNOWN'):
        asyncio.run(GameState(FakeConn([('write', response)])).get_trade_destinations(5))


@pytest.mark.parametrize('native_state, expected', [
    ('moves=0', 'Error: TRADE_DESTINATIONS_UNAVAILABLE|'),
    ('tradeManager.GetTradeRoutePath=nil', 'Error: TRADE_DESTINATIONS_UNKNOWN|'),
    ('allowed={}', 'No legal trade route destinations'),
])
def test_public_tool_keeps_unavailable_unknown_and_empty_distinct(native_state, expected):
    from civ_api import server
    from test_server import make_ctx

    conn = TradeConn()
    conn.lua.execute(native_state)
    text = asyncio.run(server.get_trade_destinations(make_ctx(game=GameState(conn)), 65541))
    assert text.startswith(expected)
    if expected.startswith("Error:"):
        assert text.outcome["code"] == expected.split()[1].rstrip("|")
        assert text.outcome["data"] == {"submitted": False, "next_command": "trade routes"}
    assert 'Unmet' not in text and 'Unseen' not in text
    assert conn.lua.eval('writes') == 0


def test_route_preview_applies_each_international_players_yield_modifiers():
    conn = TradeConn()
    conn.lua.execute("""
local original = player
player = function(id)
 local p = original(id)
 local trade = p:GetTrade()
 trade.GetInternationalYieldModifier = function(_,idx)
  assert(idx>=0 and idx<=5)
  return id==0 and 0.75 or 1.5
 end
 p.GetTrade = function()return trade end
 return p
end
for _,side in ipairs({'Origin','Destination'})do
 tradeManager['Calculate'..side..'YieldsFromPotentialRoute']=function()return {0,0,4,0,0,0}end
 tradeManager['Calculate'..side..'YieldsFromPath']=function()return {0,0,1,0,0,0}end
 tradeManager['Calculate'..side..'YieldsFromModifiers']=function()return {0,0,3,0,0,0}end
end
""")
    dest = conn.query()[0]
    assert dest.origin_yields == 'Gold:6'
    assert dest.dest_yields == 'Gold:12'


def test_full_trader_id_cannot_refer_to_replacement_in_same_slot():
    from civ_api import server
    from test_server import make_ctx

    conn = TradeConn()
    conn.lua.execute("unit.GetID=function()return 131077 end")
    result = asyncio.run(server.get_trade_destinations(make_ctx(game=GameState(conn)), 65541))
    assert 'TRADE_DESTINATIONS_UNAVAILABLE' in result and 'changed' in result
    assert conn.lua.eval('next(checks)') is None


@pytest.mark.parametrize("damage", ["lost_city", "duplicate_plot", "extra_tag"])
def test_partial_destination_set_is_not_a_complete_choice(damage):
    class BrokenDestinations(TradeConn):
        async def execute_write(self, code):
            lines = await super().execute_write(code)
            tag, raw = lines[0].split("|", 1)
            payload = json.loads(raw)
            rows = payload["rows"]
            assert len(rows) == 3
            if damage == "lost_city":
                rows.pop()
            elif damage == "duplicate_plot":
                rows[2][3] = rows[1][3]
            else:
                rows.append(["unexpected"])
            return [tag + "|" + json.dumps(payload)]

    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        BrokenDestinations().query()


def test_destination_preserves_zero_yields_when_other_side_cannot_be_priced():
    from civ_api import narrate_trade_destinations
    conn = TradeConn()
    conn.lua.execute("""
for _,part in ipairs({'PotentialRoute','Path','Modifiers'})do
 tradeManager['CalculateOriginYieldsFrom'..part]=function()return {0,0,0,0,0,0}end
end
""")
    destinations = conn.query()
    assert destinations[0].origin_yields == ""
    assert destinations[0].dest_yields is None
    assert "destination yields unknown" in narrate_trade_destinations(destinations)


def test_missing_foreign_civilization_name_never_labels_international_route_domestic():
    from civ_api import narrate_trade_destinations
    conn = TradeConn()
    conn.lua.execute("PlayerConfigurations={}")
    destinations = conn.query()
    assert not destinations[0].is_domestic
    assert destinations[0].owner_name == "Player 1"
    assert "Known (Player 1)" in narrate_trade_destinations(destinations)


@pytest.mark.parametrize("change", [
    "paths['20,20']={1,3}", "paths['20,20']={4,2}", "paths['20,20']={[1]=1,[3]=2}",
    "paths['20,20']={1,-1,2}", "paths['20,20']={1,'x',2}", "paths['20,20']={1}",
    "known.GetOwner=function() return 2 end", "known.GetID=function()return -1 end",
    "unit.GetOwner=function()return 1 end", "unit.GetID=function()return 65542 end",
    "GameInfo.Units[1].MakeTradeRoute=0", "capacity=2.5", "outgoing=-1",
    "Players[1]=player(1); Players[1].IsAlive=function()return nil end",
    "origin.GetX=function() return 11 end",
])
def test_candidates_require_consistent_trader_city_and_path(change):
    conn = TradeConn()
    conn.lua.execute(change)
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        conn.query()
    assert conn.lua.eval("writes") == 0


def test_foreign_candidate_receipt_cannot_be_reused_for_a_different_trader():
    conn = TradeConn()
    conn.query()
    from test_game_state import FakeConn
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        asyncio.run(GameState(FakeConn([("write", conn.rows)])).get_trade_destinations(131077))


def test_active_route_is_more_specific_than_zero_moves_and_full_capacity():
    conn = TradeConn()
    conn.lua.execute("""moves=0;outgoing=1;routes={{TraderUnitPlayer=0,TraderUnitID=65541,OriginCityPlayer=0,
      OriginCityID=10,DestinationCityPlayer=1,DestinationCityID=20}}""")
    with pytest.raises(ValueError, match="already has a trade route"):
        conn.query()


def test_game_over_precedes_native_route_suggestions():
    conn = TradeConn()
    conn.lua.execute("Game.GetWinningTeam=function() return 2 end")
    with pytest.raises(ValueError, match="UNAVAILABLE.*GAME_OVER"):
        conn.query()
    assert conn.lua.eval("next(checks)") is None


@pytest.mark.parametrize("change", [
    "moves=-1", "GameInfo.Units[1]=nil", "GameInfo.UnitOperations.UNITOPERATION_MAKE_TRADE_ROUTE.Hash=nil",
    "known.GetX=function() return -1 end",
    "unit.GetX=function() return -1 end; origin.GetX=unit.GetX; revealed={}",
])
def test_incomplete_route_eligibility_cannot_certify_a_choice_or_absence(change):
    conn = TradeConn()
    conn.lua.execute(change)
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        conn.query()


@pytest.mark.parametrize("change", [
    "GameInfo.Quests={}", "GameInfo.Quests=nil",
    "GameInfo.Quests.QUEST_SEND_TRADE_ROUTE.Index=0.5",
    "Game.GetQuestsManager=function() error('unknown') end",
])
def test_missing_city_state_quest_evidence_preserves_destinations(change):
    conn = TradeConn()
    conn.lua.execute("""
Players[1]=player(1)
Players[1].GetInfluence=function() return {CanReceiveInfluence=function()return true end} end
GameInfo.Quests.QUEST_SEND_TRADE_ROUTE={Index=0}
Game.GetQuestsManager=function()return {HasActiveQuestFromPlayer=function()return true end}end
""")
    assert conn.query()[0].has_quest is True
    conn.lua.execute(change)
    assert [d.has_quest for d in conn.query()] == [None, None]


@pytest.mark.parametrize('change', [
    "amount='8'", "factor='1'", "amount=math.huge", "factor=0/0", "amount=1e308;factor=2",
])
def test_bad_origin_yields_preserve_the_other_side_and_route(change):
    conn = TradeConn()
    conn.lua.execute("""
amount=8;factor=1
for id=0,1 do
 local p=player(id)
 local trade=p:GetTrade()
 trade.GetInternationalYieldModifier=function()return id==0 and factor or 1 end
 p.GetTrade=function()return trade end
 Players[id]=p
end
for _,side in ipairs({'Origin','Destination'})do
 tradeManager['Calculate'..side..'YieldsFromPotentialRoute']=function()return {0,0,side=='Origin' and amount or 3,0,0,0}end
 tradeManager['Calculate'..side..'YieldsFromPath']=function()return {0,0,0,0,0,0}end
 tradeManager['Calculate'..side..'YieldsFromModifiers']=function()return {0,0,0,0,0,0}end
end
""" + change)
    dest = conn.query()[0]
    assert dest.origin_yields is None and dest.dest_yields == 'Gold:3'


def test_preview_cannot_alias_both_origin_coordinates():
    conn = TradeConn()
    conn.lua.execute("UnitOperationTypes.PARAM_Y1=UnitOperationTypes.PARAM_X1")
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_UNKNOWN"):
        conn.query()
    assert conn.lua.eval("next(checks)") is None


@pytest.mark.parametrize("change", [
    "Game.GetWinningTeam=function()return 1 end", "Game.GetCurrentGameTurn=function() return 21 end",
    "unit.GetID=function()return 131077 end",
    "moves=0", "capacity=0", "outgoing=1",
    "unit.GetX=function()return 11 end",
    "origin.GetID=function()return 12 end",
    "known.GetOwner=function()return 2 end",
    "met[1]=false", "revealed['20,20']=false",
])
def test_preview_does_not_outlive_its_trader_or_city(change):
    conn = TradeConn()
    conn.lua.execute("local check=UnitManager.CanStartOperation;UnitManager.CanStartOperation=function(...) "
                     "local allowed=check(...); " + change + ";return allowed end")
    with pytest.raises(ValueError, match="TRADE_DESTINATIONS_(UNKNOWN|UNAVAILABLE)"):
        conn.query()
    assert conn.lua.eval("writes") == 0
