import asyncio
import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, narrate


class RouteConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute(r'''
local function city(id,name,routes)
 return {GetOwner=function() return id==10 and 0 or 1 end,GetID=function() return id end,GetName=function() return name end,
  GetTrade=function() return {GetOutgoingRoutes=function() return routes end,
   HasActiveTradingPost=function() return false end} end,
  GetReligion=function() return {GetMajorityReligion=function() return -1 end} end}
end
local function citySet(items)
 return {Members=function() return ipairs(items) end,
  FindID=function(_,id) for _,c in ipairs(items) do if c:GetID()==id then return c end end end}
end
local originYields={{YieldIndex=0,Amount=1},{YieldIndex=2,Amount=2.5}}
local destinationYields={{YieldIndex=1,Amount=3}}
local active={TraderUnitPlayer=0,TraderUnitID=101,OriginCityPlayer=0,OriginCityID=10,
 DestinationCityPlayer=1,DestinationCityID=20,OriginYields=originYields,DestinationYields=destinationYields}
local ghost={TraderUnitPlayer=0,TraderUnitID=999,OriginCityPlayer=0,OriginCityID=10,DestinationCityPlayer=1,DestinationCityID=20}
local origin=city(10,'Origin|"City"',{active,ghost})
local destination=city(20,'Dest|"City"',{})
local originCities=citySet({origin})
local destinationCities=citySet({destination})
local units={{GetID=function() return 101 end,GetType=function() return 7 end,GetMovesRemaining=function()return 2 end,
  GetX=function() return 0 end,GetY=function() return 0 end},
 {GetID=function() return 102 end,GetType=function() return 7 end,GetMovesRemaining=function()return 2 end,
  GetX=function() return 4 end,GetY=function() return 5 end}}
for _,unit in ipairs(units) do unit.GetOwner=function()return 0 end end
Players={[0]={IsAlive=function() return true end,GetTrade=function() return {GetOutgoingRouteCapacity=function() return 3 end,GetNumOutgoingRoutes=function() return 2 end} end,
  GetCities=function() return originCities end,
  GetUnits=function() return {Members=function() return ipairs(units) end} end},
 [1]={GetCities=function() return destinationCities end,
  GetInfluence=function() return {CanReceiveInfluence=function() return false end} end}}
PlayerConfigurations={[1]={GetCivilizationShortDescription=function() return 'Remote|"Civ"' end}}
Game={GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,GetTradeManager=function() return {} end,
 GetQuestsManager=function() return {} end}
GameInfo={Units={[7]={MakeTradeRoute=true}},Quests={},Religions={}}
Locale={Lookup=function(value) return value end}
''')

    async def execute_read(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return list(self.rows)

    async def execute_write(self, source):
        return await self.execute_read(source)


def test_route_lua_json_preserves_ghosts_idle_traders_labels_and_yields():
    status = asyncio.run(GameState(RouteConn()).get_trade_routes())

    assert (status.capacity, status.active_count, status.ghost_count) == (3, 1, 1)
    active, idle = status.traders
    assert active.unit_id == 101 and active.on_route is True
    assert active.route_origin == 'Origin|"City"'
    assert active.route_dest == 'Dest|"City"'
    assert active.route_owner == 'Remote|"Civ"'
    assert active.origin_yields == "Food:1 Gold:2.5"
    assert active.dest_yields == "Prod:3"
    assert (idle.unit_id, idle.x, idle.y, idle.on_route) == (102, 4, 5, False)
    text = narrate.narrate_trade_routes(status)
    assert "1 ghost route record" in text
    assert 'Origin|"City" -> Dest|"City"' in text


def test_duplicate_route_does_not_hide_following_unique_routes():
    conn = RouteConn()
    conn.lua.execute("""
local origin=Players[0]:GetCities():FindID(10)
local routes=origin:GetTrade():GetOutgoingRoutes()
table.insert(routes,2,routes[1])
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    assert status.active_count == 1 and status.ghost_count == 1


def test_route_enumeration_failure_does_not_return_a_false_idle_roster():
    conn = RouteConn()
    conn.lua.execute("""
local origin=Players[0]:GetCities():FindID(10)
origin.GetTrade=function()return{GetOutgoingRoutes=function()error('unavailable')end}end
""")
    with pytest.raises(ValueError, match='route roster'):
        asyncio.run(GameState(conn).get_trade_routes())


def test_trader_positions_moves_and_free_slots_use_current_native_state():
    conn = RouteConn()
    conn.lua.execute("""
local t=Players[0]:GetTrade()
t.GetNumOutgoingRoutes=function()return 3 end
Players[0].GetTrade=function()return t end
for _,u in Players[0]:GetUnits():Members()do
 u.GetMovesRemaining=function()return 0 end
 if u:GetID()==101 then u.GetX=function()return 9 end; u.GetY=function()return 7 end end
end
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    active, idle = status.traders
    assert (active.x, active.y) == (9, 7)
    assert idle.has_moves is False
    text = narrate.narrate_trade_routes(status)
    assert 'free route slot' not in text
    assert 'needs trade_route' not in text


def test_free_route_slot_does_not_imply_permission_to_build_another_trader():
    status = asyncio.run(GameState(RouteConn()).get_trade_routes())
    text = narrate.narrate_trade_routes(status)
    assert '1 free route slot' in text
    assert 'build/buy' not in text



def test_route_yields_preserve_small_and_negative_native_amounts():
    conn = RouteConn()
    conn.lua.execute("""
local route=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()[1]
route.OriginYields={{YieldIndex=0,Amount=1e-7},{YieldIndex=2,Amount=-2.5},{YieldIndex=2,Amount=1}}
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    assert status.traders[0].origin_yields == "Food:1e-07 Gold:-1.5"



def test_failed_pressure_read_is_distinct_from_a_city_without_a_religion():
    conn = RouteConn()
    conn.lua.execute("""
local origin=Players[0]:GetCities():FindID(10)
origin.GetReligion=function()return {GetMajorityReligion=function()return 4 end}end
GameInfo.Religions[4]={Name='Sun'}
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    active = status.traders[0]
    assert active.pressure_out is None and active.pressure_in == 0
    assert "outgoing pressure unknown" in narrate.narrate_trade_routes(status)


def test_outgoing_routes_after_a_gap_are_not_reported_as_idle():
    conn = RouteConn()
    conn.lua.execute("""
local routes=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()
routes[3],routes[1]=routes[1],nil
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    assert {t.unit_id: t.on_route for t in status.traders} == {101: True, 102: False}
    assert (status.active_count, status.ghost_count) == (1, 1)


@pytest.mark.parametrize("change", [
    "route.OriginCityPlayer=1",
    "route.OriginCityID=11",
    "local other={};for k,v in pairs(route)do other[k]=v end;other.DestinationCityID=21;table.insert(routes,other)",
])
def test_live_trader_must_have_one_consistent_route_in_its_origin_city(change):
    conn = RouteConn()
    conn.lua.execute("""
local routes=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()
local route=routes[1]
""" + change)
    with pytest.raises(ValueError, match="route roster"):
        asyncio.run(GameState(conn).get_trade_routes())


@pytest.mark.parametrize("damage", ["lost_active", "lost_idle", "duplicate_id", "bad_slots", "truncated"])
def test_corrupt_roster_cannot_report_partial_or_duplicate_traders(damage):
    import json

    class BrokenRoster(RouteConn):
        async def execute_read(self, source):
            lines = await super().execute_read(source)
            tag, raw = lines[0].split("|", 1)
            frame = json.loads(raw)
            rows = frame["rows"]
            active, idle, status = rows
            if damage == "lost_active":
                rows.remove(active)
            elif damage == "lost_idle":
                rows.remove(idle)
            elif damage == "duplicate_id":
                idle[1] = active[1]
            elif damage == "bad_slots":
                status[5] = True
            else:
                active.pop()
            return [tag + "|" + json.dumps(frame)]

    with pytest.raises(ValueError, match="route roster"):
        asyncio.run(GameState(BrokenRoster()).get_trade_routes())


def test_trade_yields_include_components_after_a_missing_index():
    conn = RouteConn()
    conn.lua.execute("""
local y=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()[1].OriginYields
y[3],y[2]=y[2],nil
""")
    active = asyncio.run(GameState(conn).get_trade_routes()).traders[0]
    assert active.origin_yields == "Food:1 Gold:2.5"


def test_missing_route_yields_distinguish_unknown_from_no_income():
    conn = RouteConn()
    conn.lua.execute("""
local r=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()[1]
r.OriginYields=nil
r.DestinationYields={}
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    active = status.traders[0]
    assert active.origin_yields is None and active.dest_yields == ""
    assert "origin yields unknown" in narrate.narrate_trade_routes(status)


@pytest.mark.parametrize("change", [
    "r.TraderUnitPlayer=1", "r.DestinationCityID=9999", "r.DestinationCityID=20.5",
    "r.DestinationCityID=10;r.DestinationCityPlayer=0",
    "r.TraderUnitID=101.5", "r.TraderUnitID=-1",
    "r.TraderUnitID='101'", "r.DestinationCityPlayer=1.5",
    "local t=Players[0]:GetTrade();t.GetNumOutgoingRoutes=function()return 0 end;Players[0].GetTrade=function()return t end",
    "for _,u in Players[0]:GetUnits():Members() do u.GetMovesRemaining=function()return -1 end end",
])
def test_inconsistent_live_route_cannot_become_a_ghost_or_release_capacity(change):
    conn = RouteConn()
    conn.lua.execute("local r=Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()[1];" + change)
    with pytest.raises(ValueError, match="route roster"):
        asyncio.run(GameState(conn).get_trade_routes())


@pytest.mark.parametrize("entry", [
    "{YieldIndex=6,Amount=4}", "{YieldIndex=0.25,Amount=2}",
    "{YieldIndex=3,Amount=0/0}", "{YieldIndex=5,Amount=math.huge}",
])
def test_unreadable_component_never_leaves_a_partial_yield(entry):
    conn = RouteConn()
    conn.lua.execute("Players[0]:GetCities():FindID(10):GetTrade():GetOutgoingRoutes()[1].OriginYields[3]=" + entry)
    trader = asyncio.run(GameState(conn).get_trade_routes()).traders[0]
    assert trader.origin_yields is None and trader.dest_yields == "Prod:3"


@pytest.mark.parametrize("value", ["G1.5?P2", "F1F2x", "invalid", "G1e999", "P1e308P1e308"])
def test_corrupt_compact_yield_cannot_drop_or_invent_income(value):
    import json
    from civ_api import lua
    conn = RouteConn()
    asyncio.run(GameState(conn).get_trade_routes())
    tag, wire = conn.rows[0].split("|", 1)
    frame = json.loads(wire)
    frame["rows"][0][13] = value
    with pytest.raises(ValueError):
        lua.parse_trade_routes_response([tag + "|" + json.dumps(frame)])


def test_trade_post_and_unknown_quest_survive_on_route():
    conn = RouteConn()
    conn.lua.execute("""
local c=Players[1]:GetCities():FindID(20)
c.GetTrade=function() return {HasActiveTradingPost=function() return true end} end
Players[1].GetInfluence=function()return {CanReceiveInfluence=function()return true end} end
GameInfo.Quests.QUEST_SEND_TRADE_ROUTE={Index=7}
Game.GetQuestsManager=function()return {HasActiveQuestFromPlayer=function()error("missing")end}end
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    text = narrate.narrate_trade_routes(status)
    assert status.traders[0].has_quest is None and "quest unknown" in text
    assert status.traders[0].has_trading_post and "Trading Post" in text


def test_unavailable_city_state_and_trading_post_are_not_negative_evidence():
    conn = RouteConn()
    conn.lua.execute("""
Players[1].GetInfluence=function() error("unknown") end
Players[1]:GetCities():FindID(20).GetTrade=function() error("unknown") end
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    trader = status.traders[0]
    assert trader.is_city_state is trader.has_quest is trader.has_trading_post is None
    assert "trading post unknown" in narrate.narrate_trade_routes(status)


@pytest.mark.parametrize("change", [
    "GameInfo.Units[7].MakeTradeRoute=0",
    "GameInfo.Units[7].MakeTradeRoute=nil",
    "GameInfo.Units[7]=nil",
    "origin.GetOwner=function()return 2 end",
    "trader.GetOwner=function()return 2 end",
    "trader.GetX=function()return -9999 end",
])
def test_unverified_trader_identity_cannot_certify_local_routes(change):
    conn = RouteConn()
    conn.lua.execute("""
local origin=Players[0]:GetCities():FindID(10)
local trader
for _,unit in Players[0]:GetUnits():Members() do if unit:GetID()==101 then trader=unit end end
""" + change)
    with pytest.raises(ValueError, match="route roster"):
        asyncio.run(GameState(conn).get_trade_routes())


def test_one_trader_census_binds_idle_and_running_units():
    conn = RouteConn()
    conn.lua.execute("""
local roster=Players[0]:GetUnits()
local members=roster.Members
reads=0
roster.Members=function()
 reads=reads+1
 if reads==1 then return members() end
 local swapped={}
 for i,u in members() do swapped[i]=u end
 swapped[2].GetID=function()return 103 end
 return ipairs(swapped)
end
Players[0].GetUnits=function()return roster end
""")
    status = asyncio.run(GameState(conn).get_trade_routes())
    assert [t.unit_id for t in status.traders] == [101, 102]
    assert conn.lua.eval("reads") == 1


@pytest.mark.parametrize("value", ["-2", "0.5", "0/0", "math.huge"])
def test_invalid_majority_cannot_create_an_observed_route_pressure(value):
    conn = RouteConn()
    conn.lua.execute("""
local origin=Players[0]:GetCities():FindID(10)
origin.GetReligion=function()return {GetMajorityReligion=function()return VALUE end}end
Game.GetTradeManager=function()return {CalculateDestinationReligiousPressureFromPotentialRoute=function()return 7 end}end
""".replace("VALUE", value))
    trader = asyncio.run(GameState(conn).get_trade_routes()).traders[0]
    assert trader.pressure_out is None and trader.religion_out == ""
    assert trader.pressure_in == 0
