"""District advice through GameState and the native Lua 5.1 query boundary."""

import asyncio

from lupa.lua51 import LuaRuntime
import pytest

from civ_api import GameState


class DistrictAdvisorConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
native_requests=0
function native_request()
 native_requests=native_requests+1
 error("advisor attempted a native mutation")
end
Game={GetLocalPlayer=function() return 0 end, GetWinningTeam=function() return -1 end}
turn,seed=41,123
Game.GetCurrentGameTurn=function()return turn end
GameConfiguration={GetValue=function()return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return "CIVILIZATION_EGYPT" end}}
Locale={Lookup=function(text) return text end}
CityOperationTypes={BUILD=1,PARAM_DISTRICT_TYPE=2}
CityOperationResults={PLOTS=1933683541,BLOCKED_PLOTS=745888826}
can_produce=true
local queue={GetCurrentProductionTypeHash=function()return 0 end,CanProduce=function(_,hash,check)
 assert((hash==10 or hash==11) and check==true)
 return can_produce
end,CreateIncompleteDistrict=native_request,Add=native_request}
city={GetOwner=function() return 0 end,GetDistricts=function() return {Members=function() return ipairs({}) end} end,GetID=function() return 65536 end,GetBuildQueue=function() return queue end}
targets={[1933683541]={1776},[745888826]={1659},[123]={1700}}
CityManager={GetCity=function(owner,index) assert(owner==0 and index==0); return city end,
 GetOperationTargets=function(c,op,params)
  assert(c==city and op==1 and (params[2]==10 or params[2]==11))
  return targets
 end,RequestOperation=native_request,RequestCommand=native_request}
UnitManager={RequestOperation=native_request,RequestCommand=native_request}
Players={[0]={IsAlive=function()return true end,GetTechs=function() return {HasTech=function() return true end} end}}
GameInfo={Districts={DISTRICT_HARBOR={Hash=10,Index=2},DISTRICT_CAMPUS={Hash=11,Index=1}},
 Yields={YIELD_FOOD={Index=0},YIELD_PRODUCTION={Index=1},YIELD_GOLD={Index=2},YIELD_SCIENCE={Index=3},YIELD_CULTURE={Index=4},YIELD_FAITH={Index=5}},
 Features={},Improvements={},Technologies={},Resources={[0]={ResourceType="RESOURCE_FISH"}},
 Terrains={[0]={Name="Coast"},[1]={Name="Plains"}}}
function plot(x,y,water,mountain,impassable)
 return {GetX=function() return x end,GetY=function() return y end,
 IsWater=function() return water end,IsMountain=function() return mountain or false end,
 IsImpassable=function() return impassable or false end,IsRiver=function() return false end,
 GetTerrainType=function() return water and 0 or 1 end,IsHills=function() return false end,
 GetFeatureType=function() return -1 end,GetDistrictType=function() return -1 end,
 GetImprovementType=function() return -1 end,GetResourceType=function() return -1 end,
 GetWonderType=function() return -1 end,
 GetAdjacencyYield=function(_,owner,cid,district,yield)
  assert(owner==0 and cid==65536)
  if x==36 and y==29 and district==2 and yield==2 then return 1 end
  if x==35 and y==28 and district==1 and yield==3 then return 1 end
  return 0
 end}
end
plots={[1776]=plot(36,29,true),[1659]=plot(39,27,false,true),
 [1700]=plot(40,28,false),[1701]=plot(35,28,false)}
local fish=plot(37,29,true)
fish.GetResourceType=function() return 0 end
local mountain=plot(35,27,false,true)
Map={GetPlotByIndex=function(index) return plots[index] end,
 GetAdjacentPlot=function(x,y,direction)
  if x==36 and y==29 and direction==0 then return fish end
  if x==35 and y==28 and direction==0 then return mountain end
 end}
''')

    async def execute_write(self, source):
        # InGame selection uses execute_write even for these pure queries.
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != "---END---"]

    def advice(self, district="DISTRICT_HARBOR"):
        return asyncio.run(GameState(self).get_district_advisor(65536, district))


@pytest.mark.parametrize("targets,expected", [
    ("nil", "ERR:NO_TARGETS|No valid placement targets found"),
    ("{}", "ERR:NO_TILES|No valid placement tiles found"),
    ("{[745888826]={1776},[123]={1700}}", "ERR:NO_TILES|No valid placement tiles found"),
    ("{[1933683541]={}}", "ERR:NO_TILES|No valid placement tiles found"),
    ("{[1933683541]=false}", "ERR:TARGETS_UNKNOWN|Native placement plots are unavailable"),
    ("{[1933683541]='unknown'}", "ERR:TARGETS_UNKNOWN|Native placement plots are unavailable"),
    ("{[1933683541]={9999}}", "ERR:TARGETS_UNKNOWN|A native placement plot could not be read"),
])
def test_missing_or_invalid_targets_do_not_fabricate_candidates(targets, expected):
    conn = DistrictAdvisorConn()
    conn.lua.execute(f"targets={targets}")
    assert conn.advice() == expected
    assert conn.lua.eval("native_requests") == 0


def test_native_fraction_negative_food_and_unknown_are_preserved_in_display():
    from civ_api import narrate_district_advisor
    conn = DistrictAdvisorConn()
    conn.lua.execute("targets={[1933683541]={1701}};plots[1701].GetAdjacencyYield=function(_,owner,cid,district,yield) if yield==0 then return -0.5 elseif yield==3 then return 4.5 elseif yield==2 then return nil else return 0 end end")
    placements = conn.advice('DISTRICT_CAMPUS')
    assert placements[0].adjacency == {'science': 4.5, 'gold': None, 'food': -0.5}
    text = narrate_district_advisor(placements, 'DISTRICT_CAMPUS')
    assert 'gold unknown' in text and '4.5 science' in text and '-0.5 food' in text
    assert 'adjacency: unknown' in text and 'unranked' in text


def test_invalid_district_identifier_never_reaches_native_query():
    conn = DistrictAdvisorConn()
    with pytest.raises(ValueError, match='DISTRICT_'):
        conn.advice('DISTRICT_CAMPUS";native_request();--')
    assert conn.lua.eval('native_requests') == 0


@pytest.mark.parametrize("visible", ["true", "false", "nil"])
def test_district_reports_improvement_and_only_visible_resource_at_risk(visible):
    from civ_api import narrate_district_advisor

    conn = DistrictAdvisorConn()
    conn.lua.execute("""
GameInfo.Improvements[5]={ImprovementType="IMPROVEMENT_FISHING_BOATS"}
plots[1776].GetImprovementType=function() return 5 end
plots[1776].GetResourceType=function() return 0 end
Players[0].GetResources=function() return {IsResourceVisible=function() return %s end} end
""" % visible)
    text = narrate_district_advisor(conn.advice(), "DISTRICT_HARBOR")
    assert "REMOVES fishing boats" in text
    assert ("DISPLACES fish" in text) == (visible == "true")
    assert ("resource unknown" in text) == (visible == "nil")
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("kind", ["district", "wonder"])
@pytest.mark.parametrize("fault", ["lost_row", "lost_tail", "duplicate", "truncated"])
def test_incomplete_placement_report_never_becomes_a_smaller_valid_list(kind, fault):
    from test_wonder_advisor_native import connection, read

    conn = connection() if kind == "wonder" else DistrictAdvisorConn()
    conn.lua.execute("targets={[1933683541]={1776,1701}}")
    execute = conn.execute_write

    async def damaged_reply(source):
        lines = await execute(source)
        if fault == "lost_row":
            return lines[1:]
        if fault == "lost_tail":
            return lines[:-1]
        if fault == "duplicate":
            return [lines[0], lines[0], *lines[2:]]
        return [lines[0].rsplit("|", 1)[0], *lines[1:]]

    conn.execute_write = damaged_reply
    with pytest.raises(ValueError, match="placement"):
        read(conn) if kind == "wonder" else conn.advice()
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize('complete,owner,allowed,expected', [
    ('false', 0, 'true', 'resume'), ('true', 0, 'true', 'NO_TILES'),
    ('false', 1, 'true', 'NO_TILES'), ('false', 0, 'false', 'CANNOT_START'),
    ('false', 0, 'nil', 'TARGETS_UNKNOWN'),
])
def test_interrupted_district_must_resume_at_its_original_site(complete, owner, allowed, expected):
    from civ_api import narrate_district_advisor
    conn = DistrictAdvisorConn()
    conn.lua.execute(f"""
targets={{}}
CityOperationTypes.PARAM_X=4;CityOperationTypes.PARAM_Y=5
CityOperationTypes.PARAM_INSERT_MODE=6;CityOperationTypes.VALUE_EXCLUSIVE=7
local district={{GetType=function() return 2 end,IsComplete=function() return {complete} end,
 GetOwner=function() return {owner} end,GetX=function() return 36 end,GetY=function() return 2 end}}
city.GetDistricts=function() return {{Members=function() return ipairs({{district}}) end}} end
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==1 and p[2]==10 and p[4]==36 and p[5]==2 and p[6]==7 and check)
 return {allowed}
end
""")
    result = conn.advice()
    if expected == 'resume':
        assert not isinstance(result, str)
        assert [(r.x, r.y) for r in result] == [(36, 2)]
        message = narrate_district_advisor(result, 'DISTRICT_HARBOR')
        assert "resume" in message.lower() and "(36,2)" in message and "no adjacency" not in message
    else:
        assert expected in result
    assert conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("allowed,damage,expected", [
    ("true", "true", "Repair"), ("false", "true", "CANNOT_START"),
    ("false", "true", "already"), ("true", "0", "TARGETS_UNKNOWN"), ("true", "false", "NO_TILES"),
])
def test_singleton_district_repairs_use_the_native_site_and_permission(allowed, damage, expected):
    from civ_api import narrate_district_advisor

    conn = DistrictAdvisorConn()
    conn.lua.execute(f"""
targets={{}}
GameInfo.Districts.DISTRICT_HARBOR.OnePerCity=true
CityOperationTypes.PARAM_X=4;CityOperationTypes.PARAM_Y=5
CityOperationTypes.PARAM_INSERT_MODE=6;CityOperationTypes.VALUE_EXCLUSIVE=7
local d={{GetType=function()return 2 end,GetOwner=function()return 0 end,
 GetX=function()return 12 end,GetY=function()return 8 end,
 IsComplete=function()return true end,IsPillaged=function()return {damage} end}}
city.GetDistricts=function()return {{Members=function()return ipairs({{d}})end}}end
CityManager.CanStartOperation=function(c,op,p,check)
 assert(c==city and op==1 and p[2]==10 and p[4]==12 and p[5]==8 and p[6]==7 and check)
 return {allowed}
end
""")
    if expected == "already":
        conn.lua.execute("""
local q=city:GetBuildQueue()
q.GetCurrentProductionTypeHash=function()return 10 end
q.GetSize=function()return 1 end
q.GetAt=function()return {Directive=3,DistrictType=2,Location={x=12,y=8}} end
CityProductionDirectives={ZONE=3}
GameInfo.Districts.DISTRICT_HARBOR.DistrictType="DISTRICT_HARBOR"
""")
    result = conn.advice()
    if expected in ("Repair", "already"):
        assert not isinstance(result, str)
        result = narrate_district_advisor(result, "DISTRICT_HARBOR")
        assert "(12,8)" in result and "Resume" not in result
    assert expected in result and conn.lua.eval("native_requests") == 0


@pytest.mark.parametrize("order", ["paused,active", "active,paused"])
def test_repeatable_district_prefers_native_queue_plot_in_either_member_order(order):
    conn = DistrictAdvisorConn()
    conn.lua.execute("""
GameInfo.Districts.DISTRICT_NEIGHBORHOOD={DistrictType="DISTRICT_NEIGHBORHOOD",Index=2,Hash=10,OnePerCity=false}
CityOperationTypes.PARAM_X=4;CityOperationTypes.PARAM_Y=5
CityOperationTypes.PARAM_INSERT_MODE=6;CityOperationTypes.VALUE_EXCLUSIVE=7
CityProductionDirectives={ZONE=3}
local q=city:GetBuildQueue()
q.GetCurrentProductionTypeHash=function()return 10 end
q.GetSize=function()return 1 end
q.GetAt=function()return {Directive=3,DistrictType=2,Location={x=12,y=8}}end
local function site(x)
 return {GetType=function()return 2 end,GetOwner=function()return 0 end,
  GetX=function()return x end,GetY=function()return 8 end,IsComplete=function()return false end}
end
local paused,active=site(11),site(12)
city.GetDistricts=function()return {Members=function()return ipairs({ORDER}) end}end
CityManager.CanStartOperation=function()return true end
""".replace("ORDER", order))
    current, = conn.advice("DISTRICT_NEIGHBORHOOD")
    assert current.active and (current.x, current.y) == (12, 8)
    assert conn.lua.eval("native_requests") == 0
