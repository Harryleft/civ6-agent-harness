"""Settlement observations must be independent of hidden foreign cities."""
import asyncio

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState


class SettleConn:
    def __init__(self):
        self.rows=[];self.lua=LuaRuntime();self.lua.globals().print=lambda v:self.rows.append(str(v))
        self.lua.execute('''
hidden=false
Game={GetLocalPlayer=function()return 0 end}
local function members(items)return {Members=function()return ipairs(items)end,GetCapitalCity=function()return items[1]end}end
local foreign={GetX=function()return 20 end,GetY=function()return 0 end,
 GetID=function()return 99 end,GetPopulation=function()error('hidden population read')end}
Players={[0]={IsAlive=function()return true end,IsMajor=function()return true end,GetTechs=function()return {}end,GetCities=function()return members({})end},
 [1]={IsAlive=function()return hidden end,IsMajor=function()return true end,GetCities=function()return members({foreign})end}}
PlayersVisibility={[0]={IsRevealed=function(_,i)return i<20 end,IsVisible=function(_,i)return i<20 end}}
GameInfo={Resources={},Technologies={}}
Map={GetGridSize=function()return 20,1 end,
 GetPlotDistance=function(a,b,c,d)return math.abs(a-c)+math.abs(b-d)end,
 GetContinentPlotsLoyalty=function()return {[0]=-7.5}end,
 GetPlot=function(x,y)
 if y~=0 or x<0 or x>20 then return nil end
 return {GetIndex=function()return x end,GetX=function()return x end,GetY=function()return y end,
 IsWater=function()return false end,IsMountain=function()return false end,
 GetOwner=function()return -1 end,IsFreshWater=function()return true end,IsCoastalLand=function()return false end,
 IsHills=function()return false end,IsRiver=function()return false end,
 GetYield=function(_,kind)return kind==0 and 1 or 0 end,GetResourceType=function()return -1 end}
 end}
''')

    async def execute_read(self, code):
        self.rows=[];self.lua.execute(code);return self.rows

    execute_write=execute_read


def read(conn):
    return asyncio.run(GameState(conn).get_global_settle_scan())


def test_hidden_city_never_changes_or_breaks_known_candidates_and_no_silent_top_ten():
    conn=SettleConn();before=read(conn)
    conn.lua.execute('hidden=true')
    after=read(conn)
    assert before==after and len(after)==20


def test_local_advice_uses_native_coordinates_at_both_edges_of_a_wrapping_map():
    conn = SettleConn()
    conn.lua.execute("""
local getPlot=Map.GetPlot
Map.GetPlot=function(x,y) return getPlot(x%20,y) end
Map.GetPlotDistance=function(x,y,tx,ty)
 local dx=math.abs(x%20-tx%20)
 return math.min(dx,20-dx)+math.abs(y-ty)
end
GameInfo.Units={[2]={FoundCity=true}}
UnitManager={GetUnit=function() return {
 GetID=function() return 65541 end,GetType=function() return 2 end,
 GetX=function() return settlerX end,GetY=function() return 0 end} end}
""")
    for start in (0, 19):
        conn.lua.globals().settlerX = start
        asyncio.run(GameState(conn).get_settle_advisor(65541))
        cells = [row.split("|")[1] for row in conn.rows if row.startswith("SETTLE|")]
        assert len(cells) == 11
        assert set(cells) == {f"{x % 20},0" for x in range(start - 5, start + 6)}


def test_empty_local_query_does_not_hide_an_extra_global_scan_or_change_scope():
    class Conn:
        calls = 0
        async def execute_write(self, code):
            self.calls += 1
            return ['NONE', 'SETTLE_TOTAL|0']
    conn=Conn()
    result=asyncio.run(GameState(conn).get_settle_advisor(65541))
    assert conn.calls==1
    assert 'local' in result and 'map settle-global' in result


def test_local_settlement_advice_requires_a_unit_with_founding_capacity():
    conn = SettleConn()
    conn.lua.execute("""
GameInfo.Units={[2]={FoundCity=false}}
UnitManager={GetUnit=function() return {
 GetID=function() return 65541 end,GetType=function()return 2 end,
 GetX=function() return 5 end,GetY=function() return 0 end} end}
""")
    state = GameState(conn)
    assert 'UNIT_CANNOT_FOUND_CITY' in asyncio.run(state.get_settle_advisor(65541))
    conn.lua.execute('GameInfo.Units[2].FoundCity=true')
    assert 'settlement terrain possibilities' in asyncio.run(state.get_settle_advisor(65541))
    conn.lua.execute('GameInfo.Units[2]=nil')
    assert 'FOUNDING_CAPABILITY_UNKNOWN' in asyncio.run(state.get_settle_advisor(65541))


@pytest.mark.parametrize('rows', [
    [], ['NONE'], ['NONE', 'SETTLE_TOTAL|1'], ['SETTLE_TOTAL|0', 'SETTLE_TOTAL|0'],
    ['SETTLE|truncated', 'SETTLE_TOTAL|0'],
    ['SETTLE|3,4|0|2|1|fresh|0|', 'SETTLE_TOTAL|2'],
])
def test_local_scan_cannot_claim_empty_or_complete_on_truncated_reply(rows):
    class Conn:
        async def execute_write(self, code):
            return rows
    with pytest.raises(ValueError, match='settlement scan incomplete'):
        asyncio.run(GameState(Conn()).get_settle_advisor(65541))


@pytest.mark.parametrize("native,expected", [
    ("return true,{feature=0}", "eligible. Founding would remove FEATURE_FOREST"),
    ("return true,{feature=12}", "eligible. Feature removal unknown"),
    ("return true,{}", "eligible"),
    ("return false,{failure={'Too close'}}", "ineligible. Too close"),
    ("return nil", "unknown"),
    ("error('unavailable')", "unknown"),
])
def test_current_tile_founding_preview_is_read_only_and_separate_from_terrain(native, expected):
    conn = SettleConn()
    conn.lua.execute("""
Game.GetWinningTeam=function() return -1 end
GameInfo.Units={[2]={UnitType="UNIT_SETTLER", FoundCity=1}}
GameInfo.Features={[0]={FeatureType="FEATURE_FOREST"}}
UnitOperationTypes={FOUND_CITY=91}
OperationResultsTypes={ALL=33}
UnitOperationResults={FEATURE_TYPE="feature",FAILURE_REASONS="failure"}
Locale={Lookup=function(v) return v end}
submissions=0
local u={GetID=function() return 65541 end,GetType=function()return 2 end,
 GetX=function() return 5 end,GetY=function() return 0 end}
UnitManager={GetUnit=function() return u end,
 RequestOperation=function() submissions=submissions+1 end,
 CanStartOperation=function(actor,op,unused,loose,results)
 assert(actor==u and op==91 and unused==nil and loose==false and results==33)
 """ + native + """
end}
""")
    result = asyncio.run(GameState(conn).get_settle_advisor(65541))
    assert f"Founding at (5,0) [unit:65541]: {expected}" in result
    assert "settlement terrain possibilities" in result
    assert conn.lua.globals().submissions == 0
    if "feature=0" not in native:
        assert "FEATURE_FOREST" not in result


@pytest.mark.parametrize("winner,expected", [(-1, "eligible"), (1, "game over")])
def test_current_founding_preview_survives_empty_candidate_list_and_respects_game_end(winner, expected):
    conn = SettleConn()
    conn.lua.globals().winner = winner
    conn.lua.execute("""
Game.GetWinningTeam=function() return winner end
GameInfo.Units={[2]={UnitType="UNIT_SETTLER",FoundCity=true}}
UnitOperationTypes={FOUND_CITY=91}
OperationResultsTypes={ALL=33}
UnitOperationResults={FEATURE_TYPE="feature"}
PlayersVisibility[0].IsVisible=function() return false end
UnitManager={GetUnit=function() return {
 GetID=function() return 65541 end,GetType=function() return 2 end,
 GetX=function() return 5 end,GetY=function() return 0 end} end,
 CanStartOperation=function() return true,{} end}
""")
    result = asyncio.run(GameState(conn).get_settle_advisor(5))
    assert f"Founding at (5,0) [unit:65541]: {expected}." in result
    assert "No local settlement terrain candidates" in result


def test_preview_for_another_settler_cannot_grant_eligibility():
    class Conn:
        async def execute_write(self, code):
            return ["FOUND_HERE|131077|5,0|eligible|FEATURE_FOREST", "NONE", "SETTLE_TOTAL|0"]

    result = asyncio.run(GameState(Conn()).get_settle_advisor(65541))
    assert "eligibility unknown" in result
    assert "FEATURE_FOREST" not in result
