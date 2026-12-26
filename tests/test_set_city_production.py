"""Tests for set_city_production silent-failure detection.

The game's CityManager.RequestOperation is fire-and-forget; even when
CanStartOperation returned true, it can silently no-op if the queue is
in a degenerate state. The OK-path verification catches this.
"""

import asyncio

import pytest

from civ_api import GameState
from action_scope_support import scope_rows, with_action_identity


def test_nonempty_queue_without_current_item_reports_native_state_without_diagnosing_corruption():
    from civ_api import narrate_cities
    from test_resource_hint_visibility import ResourceConn

    conn = ResourceConn()
    conn.lua.execute("""
city.GetBuildQueue=function() return {
 GetSize=function() return 1 end, GetCurrentProductionTypeHash=function() return 0 end,
 GetTurnsLeft=function() return -1 end} end
""")
    cities, _ = asyncio.run(GameState(conn).get_cities())
    assert cities[0].currently_building == "QUEUE_CURRENT_ITEM_UNKNOWN"
    assert cities[0].production_turns_left == -1
    for compact in (True, False):
        report = narrate_cities(cities, compact=compact)
        assert "nonempty queue" in report and "current item hash is zero" in report
        assert "CORRUPTED" not in report and "INVALID QUEUE" not in report


class _StubConnection:
    """Stubs execute_write and execute_read with queued responses."""

    def __init__(self, write_lines, read_lines):
        self._write = list(write_lines)
        self._read = list(read_lines)
        self.submissions = 0

    async def execute_write(self, lua):
        if 'print("ACTION_SCOPE|' in lua:
            return scope_rows()
        self.submissions += 1
        return self._write.pop(0)

    async def execute_read(self, lua):
        if not self._read:
            raise ConnectionError("confirmation unavailable")
        return with_action_identity(lua, self._read.pop(0))


def _gs(write_lines, read_lines) -> GameState:
    return GameState(_StubConnection(write_lines, read_lines))


def test_ok_path_verified():
    conn = production_engine()
    result = asyncio.run(GameState(conn).set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert result == "PRODUCING|UNIT_WARRIOR|3 turns"
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("item_type,item_name,x,y", [
    ("TROOP", "UNIT_SCOUT", None, None),
    ("BUILDING", "BUILDING_MONUMENT", None, 3),
    ("BUILDING", "BUILDING_MONUMENT", 4, None),
])
def test_invalid_production_intent_stops_before_submission(item_type, item_name, x, y):
    state = _gs([["OK:PRODUCING|"+item_name]], [["CONFIRMED|6 turns"]])
    result = asyncio.run(state.set_city_production(65536, item_type, item_name, x, y))
    assert result.outcome["status"] == "not_submitted"
    assert state.conn.submissions == 0


def test_unlisted_items_use_native_refusal_and_category_specific_ownership():
    from civ_api import lua as lq
    from test_purchase_quotes import QuoteConn

    conn = QuoteConn()
    conn.lua.execute("""
city.GetBuildQueue=function() return {GetSize=function()return 0 end,CanProduce=function() return false end} end
city.GetBuildings=function() return {HasBuilding=function() return true end} end
GameInfo.Buildings.BUILDING_MONUMENT.PrereqDistrict="DISTRICT_COMMERCIAL_HUB"
CityOperationTypes.PARAM_INSERT_MODE="mode"; CityOperationTypes.VALUE_EXCLUSIVE=1
CityOperationResults={FAILURE_REASONS="why"}
CityManager.CanStartOperation=function() return false,{why={"native refusal"}} end
CityManager.RequestOperation=function() error("unexpected submission") end
""")
    for kind, item in (("BUILDING", "BUILDING_MONUMENT"), ("UNIT", "UNIT_WARRIOR")):
        lines = asyncio.run(conn.execute_write(lq.build_produce_item(65537, kind, item, token='test')))
        result = "\n".join(lines)
        assert "native refusal" in result and "requires DISTRICT_" not in result
        assert ("already built" in result) == (kind == "BUILDING")


def production_engine():
    from test_mutation_entry_audit import ProductionConn
    conn = ProductionConn()
    conn.lua.execute("""
local q=city:GetBuildQueue()
city.GetBuildQueue=function() return q end
GameInfo.Units.UNIT_WARRIOR.Index=4
GameInfo.Units.UNIT_WARRIOR.UnitType="UNIT_WARRIOR"
GameInfo.Units[10]=GameInfo.Units.UNIT_WARRIOR
CityProductionDirectives={TRAIN=0,CONSTRUCT=1,ZONE=2,PROJECT=3}
q.GetCurrentProductionTypeHash=function() return production=="UNIT_WARRIOR" and 10 or 22 end
q.GetSize=function() return 1 end
q.GetAt=function(_,i) assert(i==0); return {UnitType=4,Directive=0,MilitaryFormationType=0} end
""")
    return conn


@pytest.mark.parametrize('delivery', ['before_entry', 'refused', 'lost_after_entry'])
def test_old_queue_is_not_proof_that_operation_reached_the_game(delivery, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute("production='UNIT_WARRIOR'")
    original = conn.execute_write
    if delivery == 'refused':
        conn.lua.execute("CityManager.RequestOperation=function() table.insert(submissions,'refused');return false end")

    async def lose(code):
        if "CityManager.RequestOperation(pCity," in code and delivery != 'refused':
            if delivery == 'lost_after_entry':
                await original(code)
            raise ConnectionError('lost')
        return await original(code)

    conn.execute_write = lose
    game = GameState(conn)
    def command():
        return asyncio.run(game.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert "OUTCOME_UNKNOWN" in command()
    result = command()
    if delivery == 'lost_after_entry':
        assert result.startswith('PRODUCING|UNIT_WARRIOR')
    else:
        assert 'OUTCOME_UNKNOWN' in result and game.pending_action_summary
    assert conn.lua.eval('#submissions') == (delivery != 'before_entry')


@pytest.mark.parametrize('damage', ['wrong_ack', 'wrong_head', 'duplicate', 'wrong_owner'])
def test_production_cannot_use_ambiguous_or_foreign_confirmation(damage, fast_action_confirmation):
    conn = production_engine()
    original = conn.execute_write

    async def corrupt(code):
        if 'ACTION_IDENTITY|' in code:
            if damage == 'wrong_head':
                conn.lua.execute('city:GetBuildQueue().GetAt=function() return {UnitType=8,Directive=0} end')
            if damage == 'wrong_owner':
                conn.lua.execute('city.GetOwner=function() return 2 end')
        rows = await original(code)
        if damage == 'wrong_ack':
            return [r.replace('OK:PRODUCING|UNIT_WARRIOR', 'OK:PRODUCING|UNIT_SCOUT') for r in rows]
        if damage == 'duplicate' and 'ACTION_IDENTITY|' in code:
            rows += [r for r in rows if r.startswith(('CONFIRMED|','PRODUCTION|'))]
        return rows

    conn.execute_write = corrupt
    game = GameState(conn)
    result = asyncio.run(game.set_city_production(65537, 'UNIT', 'UNIT_WARRIOR'))
    if damage == 'wrong_ack':
        assert result.startswith('PRODUCING|UNIT_WARRIOR')
    else:
        assert 'OUTCOME_UNKNOWN' in result
    assert conn.lua.eval('#submissions') == 1


def test_existing_neighborhood_cannot_substitute_for_queued_plot(fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute("""
local d={DistrictType='DISTRICT_NEIGHBORHOOD',Index=2,Hash=22}
GameInfo.Districts={[2]=d,[22]=d,DISTRICT_NEIGHBORHOOD=d}
CityOperationTypes.PARAM_DISTRICT_TYPE='district'
CityOperationTypes.PARAM_X='x';CityOperationTypes.PARAM_Y='y'
local q=city:GetBuildQueue()
queueX=18
q.GetAt=function() return {DistrictType=2,Directive=2,Location={x=queueX,y=16}} end
city.GetDistricts=function() return {Members=function() return ipairs({
 {GetOwner=function()return 0 end,GetType=function()return 2 end,GetX=function()return 19 end,GetY=function()return 16 end},
 {GetOwner=function()return 0 end,GetType=function()return 2 end,GetX=function()return 18 end,GetY=function()return 16 end}
}) end} end
production_deferred=true
""")
    state = GameState(conn)
    def command():
        return asyncio.run(state.set_city_production(65537, 'DISTRICT', 'DISTRICT_NEIGHBORHOOD', 19, 16))
    assert 'OUTCOME_UNKNOWN' in command()
    conn.lua.execute('queueX=19')
    assert command().startswith('PRODUCING|DISTRICT_NEIGHBORHOOD')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("bad", ["1.5", "0/0", "math.huge", "nil", "-1"])
def test_trader_build_requires_known_integral_capacity(bad):
    from civ_api import lua
    from test_purchase_quotes import QuoteConn
    conn = QuoteConn()
    conn.lua.execute("""
local trader=GameInfo.Units.UNIT_WARRIOR
trader.UnitType='UNIT_TRADER';GameInfo.Units.UNIT_TRADER=trader
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return BAD end} end
CityOperationTypes.PARAM_INSERT_MODE="mode"; CityOperationTypes.VALUE_EXCLUSIVE=1
CityManager.RequestOperation=function() table.insert(submissions, 'build') end
""".replace("BAD", bad))
    result = asyncio.run(conn.execute_write(lua.build_produce_item(65537, "UNIT", "UNIT_TRADER", token="trade")))
    assert conn.lua.eval("#submissions") == 0
    assert any("PREFLIGHT_UNAVAILABLE" in line for line in result)


@pytest.mark.parametrize("invalid", ["0", '"false"', "nil", "error('missing')"])
def test_production_submission_requires_typed_visibility(invalid):
    conn = production_engine()
    conn.lua.execute("city:GetBuildQueue().CanProduce=function()return " + invalid + " end")
    result = asyncio.run(GameState(conn).set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert result.outcome["status"] == "not_submitted"
    assert "PREFLIGHT_UNAVAILABLE" in result and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("damage", [
    "GameInfo.Units.UNIT_WARRIOR.Hash=0",
    "GameInfo.Units.UNIT_WARRIOR.Index=-1",
    "GameInfo.Units.UNIT_WARRIOR.UnitType='UNIT_SCOUT'",
    "CityOperationTypes.VALUE_EXCLUSIVE=nil",
    "CityOperationTypes.PARAM_INSERT_MODE=CityOperationTypes.PARAM_UNIT_TYPE",
    "CityManager.CanStartOperation=function() city_id=131073;return true end",
    "CityManager.CanStartOperation=function() Game.GetWinningTeam=function()return 1 end;return true end",
])
def test_no_order_for_unidentified_or_replaced_production_inputs(damage, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute(damage)
    state = GameState(conn)
    result = asyncio.run(state.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==0") and state.pending_action_summary is None


@pytest.mark.parametrize("size", ["1.5", "0/0", "math.huge"])
def test_queue_size_must_certify_a_real_head(size, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute("city:GetBuildQueue().GetSize=function()if #submissions==0 then return 1 end;return " + size + " end")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("time,expected", [("7", "|7 turns"), ("nil", ""), ("error('no estimate')", ""), ("1.5", "")])
def test_production_time_comes_from_verified_queue_not_submission_hint(time, expected):
    conn = production_engine()
    conn.lua.execute("""
city:GetBuildQueue().GetTurnsLeft=function(_,hash)
 if hash then return 99 end
 return """ + time + """
end
""")
    result = asyncio.run(GameState(conn).set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert result == "PRODUCING|UNIT_WARRIOR" + expected
    assert conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("kind,item", [("UNIT","UNIT_WARRIOR"), ("PROJECT","PROJECT_SEND_AID")])
def test_unplaced_order_cannot_silently_discard_coordinates(kind, item):
    state = _gs([], [])
    result = asyncio.run(state.set_city_production(65537, kind, item, 0, 1))
    assert result.outcome["status"] == "not_submitted" and state.conn.submissions == 0


@pytest.mark.parametrize("change", [
    "turn=42", "seed=10", "busy=true", "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "CityManager.GetCity=function()return nil end",
    "GameInfo.Units.UNIT_WARRIOR.Index=7", "GameInfo.Units.UNIT_WARRIOR.Hash=75",
    "GameInfo.Units.UNIT_WARRIOR.UnitType='UNIT_SCOUT'",
    "GameInfo.Units.UNIT_WARRIOR={Hash=6,Index=2,UnitType='UNIT_WARRIOR'}",
    "CityOperationTypes.BUILD=7", "params.insert=2", "params.unit=9",
])
def test_production_revalidates_approval_at_dispatch(change, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute(f"CityManager.CanStartOperation=function(_,_,params) {change};return true end")
    state = GameState(conn)
    reply = asyncio.run(state.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert conn.lua.eval("#submissions==0") and not state.pending_action_summary
    assert reply.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("change", [
    "turn=42", "seed=10", "busy=true", "city_id=131073", "city.GetOwner=function()return 1 end",
    "production='UNIT_SCOUT'", "GameInfo.Units.UNIT_WARRIOR.Index=5",
    "q.GetAt=function()return {Directive=0,UnitType=3} end",
    "q.GetCurrentProductionTypeModifier=function()return 1 end",
    "q.GetAt=function()return {Directive=0,UnitType=4,MilitaryFormationType=2} end",
])
def test_production_eta_must_still_belong_to_the_confirmed_queue(change, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute(f"local q=city:GetBuildQueue();q.GetTurnsLeft=function(){change};return 3 end")
    state = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(state.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
        assert "OUTCOME_UNKNOWN" in reply and state.pending_action_summary
        assert conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("change", [
    "return 0", "return 'ok'",
    """GameInfo.Units.UNIT_WARRIOR.Index=6
       city:GetBuildQueue().GetAt=function()return {Directive=0,UnitType=6} end""",
])
def test_production_cannot_confirm_an_unverified_return_or_remapped_item(change, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute(f"""local request=CityManager.RequestOperation
    CityManager.RequestOperation=function(...) request(...);{change} end""")
    game = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(game.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
        assert conn.lua.eval("#submissions==1")


@pytest.mark.parametrize("kind,product,code,query", [
    ("DISTRICT","DISTRICT_THEATER","CANNOT_START","city district 131073 DISTRICT_THEATER"),
    ("DISTRICT","DISTRICT_THEATER","MISSING_COORDS","city district 131073 DISTRICT_THEATER"),
    ("BUILDING","BUILDING_EIFFEL_TOWER","ALREADY_PLACED","city wonder 131073 BUILDING_EIFFEL_TOWER"),
    ("BUILDING","BUILDING_EIFFEL_TOWER","MISSING_COORDS","city wonder 131073 BUILDING_EIFFEL_TOWER"),
])
def test_placement_refusals_point_to_existing_site_or_legal_tiles(kind, product, code, query):
    from civ_api import command_disposition, parse_command
    args = dict(city_id=131073, item_type=kind, item_name=product)
    advice = command_disposition("set_city_production", args, {}, {"code": code, "message": ""}, readonly=False)
    assert advice["next_command"] == query and parse_command(query).tool.startswith("get_")


@pytest.mark.parametrize("capacity,turns", [("2",5), ("1",-1), ("nil",-1)])
def test_queued_trader_estimate_requires_a_free_unit_slot(capacity,turns):
    from civ_api import narrate_cities
    from test_resource_hint_visibility import ResourceConn
    conn = ResourceConn()
    conn.lua.execute("""
    GameInfo.Units=rows({{UnitType="UNIT_TRADER",Index=2,Hash=12}})
    city.GetBuildQueue=function() return {GetSize=function() return 1 end,
        GetCurrentProductionTypeHash=function() return 12 end,GetTurnsLeft=function() return 5 end} end
    local u={GetOwner=function() return 0 end,GetID=function() return 65537 end,GetType=function() return 2 end}
    Players[0].GetUnits=function() return {Members=function() return pairs({u}) end} end
    Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return CAP end} end
    """.replace("CAP",capacity))
    cities,_ = asyncio.run(GameState(conn).get_cities())
    city, = cities
    assert city.currently_building=="UNIT_TRADER" and city.production_turns_left==turns
    text = narrate_cities(cities)
    assert ("UNIT_TRADER (5 turns)" in text) == (turns==5)
    assert ("check trade capacity" in text) == (turns<0)


@pytest.mark.parametrize("change", [
    "Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function() return 1 end} end",
    "units[196608].owner=2", "GameInfo.Units[11].Index=13",
    "units[196609]=units[196608]", "units[196608].id=-1",
])
def test_trader_slot_must_still_exist_after_native_authorization(change):
    from civ_api import lua
    from test_purchase_quotes import QuoteConn
    conn = QuoteConn()
    conn.lua.execute("""
    local t=GameInfo.Units.UNIT_WARRIOR
    t.UnitType="UNIT_TRADER";GameInfo.Units.UNIT_TRADER=t
    Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return 3 end} end
    CityOperationTypes.PARAM_INSERT_MODE="mode";CityOperationTypes.VALUE_EXCLUSIVE=1
    CityManager.CanStartOperation=function() CHANGE;return true end
    CityManager.RequestOperation=function() table.insert(submissions, 'build') end
    """.replace("CHANGE",change))
    result = asyncio.run(conn.execute_write(lua.build_produce_item(65537,"UNIT","UNIT_TRADER",token="trade")))
    assert conn.lua.eval("#submissions")==0
    assert any("TRADER_CAP" in line for line in result)


def test_trader_cap_refusal_returns_a_query_for_the_rejected_item():
    from civ_api import command_disposition
    hint = command_disposition("set_city_production",
        {"city_id":131073,"item_type":"UNIT","item_name":"UNIT_TRADER"}, {},
        {"code":"TRADER_CAP","message":"capacity"}, readonly=False)
    assert hint["next_command"]=="city production 131073 --item-type UNIT --item UNIT_TRADER"


@pytest.mark.parametrize("head,modifier", [("1", "1"), ("2", "2"), ("nil", "0"), ("0", "nil"), ("0", "1"), ("2", "0")])
def test_ordinary_order_requires_matching_native_formation(head, modifier, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute("""
production="UNIT_WARRIOR"
production_deferred=true
local q=city:GetBuildQueue()
q.GetAt=function()return {Directive=0,UnitType=4,MilitaryFormationType=HEAD} end
q.GetCurrentProductionTypeModifier=function()return MODIFIER end
""".replace("HEAD", head).replace("MODIFIER", modifier))
    game = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(game.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
        assert reply.outcome["status"] == "unknown" and game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "owner=1", "owner=nil", "q.GetTurnsLeft=function()sites={};return 3 end",
    "q.GetTurnsLeft=function()owner=1;return 3 end",
    "site.GetCity=function()return {GetOwner=city.GetOwner,GetID=function()return 131073 end}end",
])
def test_district_needs_the_same_owned_plot_through_eta(change, fast_action_confirmation):
    conn = production_engine()
    conn.lua.execute("""
GameInfo.Districts={DISTRICT_NEIGHBORHOOD={DistrictType="DISTRICT_NEIGHBORHOOD",Index=2,Hash=22}}
CityOperationTypes.PARAM_DISTRICT_TYPE='district'
CityOperationTypes.PARAM_X='x';CityOperationTypes.PARAM_Y='y'
owner=0
local site={GetType=function()return 2 end,GetX=function()return 19 end,GetY=function()return 16 end,
 GetOwner=function()return owner end,GetCity=function()return city end}
local sites={site}
city.GetDistricts=function()return {Members=function()return ipairs(sites)end}end
local q=city:GetBuildQueue()
q.GetAt=function()return {DistrictType=2,Directive=2,Location={x=19,y=16}} end
production_deferred=true
""" + change)
    game = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(game.set_city_production(65537, "DISTRICT", "DISTRICT_NEIGHBORHOOD", 19, 16))
        assert reply.outcome["status"] == "unknown" and game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("initial,after", [(2, 1), (3, 3), (1, 2), (0, 2)])
def test_exclusive_production_preserves_tail_even_if_queue_grows_during_permission(initial, after):
    conn = production_engine()
    conn.lua.execute(f"""
size={initial}
city:GetBuildQueue().GetSize=function()return size end
CityManager.CanStartOperation=function()size={after};return true end
""")
    game = GameState(conn)
    reply = asyncio.run(game.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert reply.outcome["status"] == "not_submitted" and game.pending_action_summary is None
    assert "QUEUE_REPLACEMENT_REQUIRED" in reply and "city queue 65537" in reply
    assert "city queue-replace 65537 1 UNIT_WARRIOR --expect <revision>" in reply
    assert conn.lua.eval("#submissions") == 0 and conn.lua.eval("size") >= 2


@pytest.mark.parametrize("size", ["nil", "false", "-1", "1.5", "0/0", "error('unavailable')"])
def test_exclusive_production_requires_readable_queue_size(size):
    conn = production_engine()
    conn.lua.execute("city:GetBuildQueue().GetSize=function()return " + size + " end")
    game = GameState(conn)
    reply = asyncio.run(game.set_city_production(65537, "UNIT", "UNIT_WARRIOR"))
    assert reply.outcome["status"] == "not_submitted" and game.pending_action_summary is None
    assert "PREFLIGHT_UNAVAILABLE" in reply and conn.lua.eval("#submissions") == 0


def placement_engine(kind):
    if kind == "BUILDING":
        from test_wonder_production import WonderConn
        conn = WonderConn(old_site=10, fault=None)
        item = "BUILDING_PYRAMIDS"
    else:
        conn = production_engine()
        conn.lua.execute("""
GameInfo.Districts={DISTRICT_CAMPUS={DistrictType="DISTRICT_CAMPUS",Index=2,Hash=22}}
CityOperationTypes.PARAM_DISTRICT_TYPE="district"
CityOperationTypes.PARAM_X="x";CityOperationTypes.PARAM_Y="y"
city:GetBuildQueue().GetAt=function()return {DistrictType=2,Directive=2,Location={x=11,y=15}} end
local d={GetType=function()return 2 end,GetX=function()return 11 end,GetY=function()return 15 end,
 GetOwner=function()return 0 end,GetCity=function()return city end}
city.GetDistricts=function()return {Members=function()return ipairs({d})end}end
production_deferred=true
""")
        item = "DISTRICT_CAMPUS"
    conn.lua.execute("""
owner,assigned,px=0,65537,11
Map={GetPlot=function(x,y)return {GetX=function()return px end,GetY=function()return y end,
 GetOwner=function()return owner end,GetWonderType=function()return x==site and 4 or -1 end}end}
Cities={GetPlotPurchaseCity=function()return {GetOwner=function()return 0 end,GetID=function()return assigned end}end}
""")
    return conn, (65537, kind, item, 11, 15)


@pytest.mark.parametrize("kind", ["DISTRICT", "BUILDING"])
@pytest.mark.parametrize("change", ["owner=1", "assigned=131073", "px=10"])
def test_foreign_or_wrapped_production_plot_never_submits(kind, change, fast_action_confirmation):
    conn, args = placement_engine(kind)
    conn.lua.execute("CityManager.CanStartOperation=function() " + change + ";return true end")
    reply = asyncio.run(GameState(conn).set_city_production(*args))
    assert reply.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("kind", ["DISTRICT", "BUILDING"])
def test_native_refusal_precedes_plot_conflict(kind):
    conn, args = placement_engine(kind)
    conn.lua.execute("assigned=131073;CityManager.CanStartOperation=function()return false end")
    reply = asyncio.run(GameState(conn).set_city_production(*args))
    assert "CANNOT_START" in reply and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("kind", ["DISTRICT", "BUILDING"])
def test_plot_city_change_during_eta_retains_original_request(kind, fast_action_confirmation):
    conn, args = placement_engine(kind)
    conn.lua.execute("city:GetBuildQueue().GetTurnsLeft=function()assigned=131073;return 3 end")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_city_production(*args))
    conn.lua.execute("assigned=65537;city:GetBuildQueue().GetTurnsLeft=function()return 3 end")
    assert asyncio.run(state.set_city_production(*args)).outcome["status"] == "confirmed"
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("kind", ["DISTRICT", "BUILDING"])
def test_queue_replacement_hint_keeps_site(kind):
    conn, args = placement_engine(kind)
    conn.lua.execute("city:GetBuildQueue().GetSize=function()return 2 end")
    reply = asyncio.run(GameState(conn).set_city_production(*args))
    assert f"city queue-replace 65537 1 {args[2]} --x 11 --y 15 --expect <revision>" in reply
    assert conn.lua.eval("#submissions") == 0
