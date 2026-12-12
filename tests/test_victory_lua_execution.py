"""Native victory facts through public GameState, with isolated Lua 5.1 data."""

import asyncio

from lupa.lua51 import LuaRuntime

from civ_api import GameState
from civ_api import narrate_victory_progress


class VictoryConn:
    def __init__(self):
        self.lua=LuaRuntime()
        self.rows=[]
        self.calls=[]
        self.lua.globals().print=lambda row:self.rows.append(str(row))
        self.lua.execute('''
turn=80
science={[0]=0,[1]=0,[2]=30}
needed=33.5
ports={[0]=1,[1]=1,[2]=4}
completed={}
current_hash=-1
listed,ready=true,false
Game={GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return turn end,
      IsVictoryEnabled=function() return true end}
GlobalParameters={DIPLOMATIC_VICTORY_POINTS_REQUIRED=20}
Locale={Lookup=function(value) return value end}
local function iterable(rows,field)
    local result={}
    for _,row in ipairs(rows) do
        result[row.Index]=row
        if field then result[row[field]]=row end
    end
    return setmetatable(result,{__call=function() local i=0;return function() i=i+1;return rows[i] end end})
end
GameInfo={
    Projects=iterable({
        {Index=201,Hash=501,ProjectType="PROJECT_LAUNCH_EARTH_SATELLITE",Name="Satellite",PrereqTech="TECH_MODDED_ROCKETS"},
        {Index=202,Hash=502,ProjectType="PROJECT_LAUNCH_MOON_LANDING",Name="Moon",PrereqTech="TECH_SATELLITES"},
        {Index=203,Hash=503,ProjectType="PROJECT_LAUNCH_MARS_BASE",Name="Mars",PrereqTech="TECH_NANOTECHNOLOGY"},
        {Index=204,Hash=504,ProjectType="PROJECT_LAUNCH_EXOPLANET_EXPEDITION",Name="Exoplanet",PrereqTech="TECH_SMART_MATERIALS"},
    },"ProjectType"),
    Technologies={TECH_MODDED_ROCKETS={Index=10},TECH_SATELLITES={Index=11},
                  TECH_NANOTECHNOLOGY={Index=12},TECH_SMART_MATERIALS={Index=13}},
    Districts={[1]={DistrictType="DISTRICT_SPACEPORT"}},Religions={},
    Victories=iterable({{Index=1,VictoryType="VICTORY_TECHNOLOGY"},
        {Index=2,VictoryType="VICTORY_CULTURE"},{Index=3,VictoryType="VICTORY_DIPLOMATIC"},
        {Index=4,VictoryType="VICTORY_RELIGIOUS"},{Index=5,VictoryType="VICTORY_CONQUEST"}},"VictoryType"),
}
Players,PlayerConfigurations={},{}
for owner=0,2 do
    local id=owner
    local queue={
        GetCurrentProductionTypeHash=function() return current_hash end,
        GetProductionCost=function() return 100 end,GetProductionProgress=function() return 10 end,
        GetProjectCost=function() return 100 end,GetProjectProgress=function() return 10 end,
        GetTurnsLeft=function() return 4 end,
        CanProduce=function(_,hash,exclusion,results)
            assert(hash>=501 and hash<=504)
            if exclusion then return listed end
            assert(exclusion==false and results==true)
            return ready
        end,
    }
    local city={GetName=function() return "Capital" end,GetPopulation=function() return 5 end,
        GetYield=function() return 10 end,IsOriginalCapital=function() return true end,
        GetBuildQueue=function() return queue end,
        GetDistricts=function() return {Members=function()
            local rows={}
            for i=1,ports[id] do rows[i]={GetType=function() return 1 end,IsComplete=function() return true end} end
            return ipairs(rows)
        end} end,
    }
    local stats={
        GetScienceVictoryPoints=function() return science[id] end,
        GetScienceVictoryPointsTotalNeeded=function() return needed end,
        GetScienceVictoryPointsPerTurn=function() return 2 end,
        GetNumProjectsAdvanced=function(_,index) return completed[index] or 0 end,
        GetDiplomaticVictoryPoints=function() return 0 end,GetTourism=function() return 2 end,
        GetMilitaryStrength=function() return 100 end,GetNumTechsResearched=function() return 10 end,
        GetNumCivicsCompleted=function() return 10 end,GetNumCitiesFollowingReligion=function() return 0 end,
    }
    local culture={GetStaycationers=function() return id==2 and 40 or 20 end,
        GetTouristsTo=function() return 1 end,GetTouristsFrom=function() return 0 end,
        IsDominantOver=function() return false end,GetCultureYield=function() return 5 end}
    Players[id]={IsAlive=function() return true end,IsMajor=function() return true end,
        GetTeam=function() return id end,GetStats=function() return stats end,
        GetScore=function() return 100 end,GetCulture=function() return culture end,
        GetReligion=function() return {GetReligionTypeCreated=function() return -1 end,
                                     GetReligionInMajorityOfCities=function() return -1 end} end,
        GetTechs=function() return {HasTech=function() return true end,GetScienceYield=function() return 10 end} end,
        GetTreasury=function() return {GetGoldYield=function() return 10 end,GetTotalMaintenance=function() return 2 end} end,
        GetDiplomacy=function() return {HasMet=function(_,other) return other~=2 end} end,
        GetCities=function() return {Members=function() return ipairs({city}) end,
                                    GetCapitalCity=function() return city end} end,
    }
    PlayerConfigurations[id]={GetCivilizationShortDescription=function() return id==2 and "Hidden rival" or id==1 and "Known rival" or "Our civilization" end}
end
Map={GetCityPlots=function() return {GetPurchasedPlots=function() return {1,2,3} end} end}
''')

    async def execute_write(self,source):
        self.calls.append(source)
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row!='---END---']


def run(awaitable):
    return asyncio.run(awaitable)


def test_project_native_queue_and_completion_take_precedence_and_missing_api_is_unknown():
    conn=VictoryConn()
    conn.lua.execute('science[0]=15; completed[201]=1; current_hash=501; listed=true; ready=true')
    projects=run(GameState(conn).get_victory_progress()).space_projects
    satellite=projects[0]
    assert satellite.status=='building'
    assert (satellite.progress_pct,satellite.turns_remaining,satellite.cost)==(10,4,100)
    assert satellite.city_name=='Capital'
    conn.lua.execute('current_hash=-1')
    assert run(GameState(conn).get_victory_progress()).space_projects[0].status=='completed'
    conn.lua.execute('Players[0]:GetStats().GetNumProjectsAdvanced=nil')
    projects=run(GameState(conn).get_victory_progress()).space_projects
    assert all(project.status=='unknown' and project.completed_count is None for project in projects)


def test_base_rules_only_report_existing_milestones_including_mars_habitation():
    conn=VictoryConn()
    conn.lua.execute('''
GameInfo.Projects.PROJECT_LAUNCH_MARS_BASE=nil
GameInfo.Projects.PROJECT_LAUNCH_EXOPLANET_EXPEDITION=nil
for index,key in ipairs({'PROJECT_LAUNCH_MARS_REACTOR','PROJECT_LAUNCH_MARS_HABITATION','PROJECT_LAUNCH_MARS_HYDROPONICS'}) do
    GameInfo.Projects[key]={Index=210+index,Hash=501,ProjectType=key,Name=key,PrereqTech='TECH_MODDED_ROCKETS'}
end
''')
    facts=run(GameState(conn).get_victory_progress())
    assert {project.project_type for project in facts.space_projects}=={
        'PROJECT_LAUNCH_EARTH_SATELLITE','PROJECT_LAUNCH_MOON_LANDING',
        'PROJECT_LAUNCH_MARS_REACTOR','PROJECT_LAUNCH_MARS_HABITATION','PROJECT_LAUNCH_MARS_HYDROPONICS',
    }
    assert all(project.status=='blocked' and project.has_tech for project in facts.space_projects)


def test_risk_uses_native_fractional_progress_and_real_culture_and_diplomatic_requirements():
    conn=VictoryConn()
    conn.lua.execute('''
science[1]=25.5
GlobalParameters.DIPLOMATIC_VICTORY_POINTS_REQUIRED=25
Players[1]:GetStats().GetDiplomaticVictoryPoints=function() return 13 end
Players[1]:GetCulture().GetTouristsTo=function() return 40 end
''')
    text=narrate_victory_progress(run(GameState(conn).get_victory_progress()))
    assert '25.5/33.5 VP | near requirement (>=75%)' in text
    assert 'visiting tourists 40/41 (>=75%)' in text
    assert 'diplomatic 13/25 VP (>=50%)' in text
    assert 'Hidden rival' not in text


def test_unknown_critical_native_fields_remain_unknown_without_default_requirements():
    conn=VictoryConn()
    conn.lua.execute('''
needed=0/0
science[1]=math.huge
GlobalParameters.DIPLOMATIC_VICTORY_POINTS_REQUIRED=nil
Players[1]:GetCulture().GetStaycationers=nil
''')
    facts=run(GameState(conn).get_victory_progress())
    rival=next(player for player in facts.players if player.player_id==1)
    assert rival.science_vp is None and rival.science_vp_needed is None
    assert facts.diplomatic_vp_needed is None
    assert facts.players[0].culture_required is None
    text=narrate_victory_progress(facts)
    assert 'unknown/unknown VP' in text
    assert 'Unknown observations:' in text
    assert '/50 VP' not in text and '/20 VP' not in text


def test_religion_slots_follow_map_rules_and_founded_religions_survive_elimination():
    conn = VictoryConn()
    conn.lua.execute("""
Map.GetMapSize=function()return 4 end
GameInfo.Maps={[4]={MapSizeType='MAPSIZE_LARGE'}}
GameInfo.Map_GreatPersonClasses=function()
 local rows={{MapSizeType='MAPSIZE_LARGE',GreatPersonClassType='GREAT_PERSON_CLASS_PROPHET',MaxWorldInstances=6}}
 local i=0;return function()i=i+1;return rows[i]end
end
Game.GetReligion=function()return{
 GetReligions=function()return {{Religion=0},{Religion=2}}end,
 HasBeenFounded=function(_,i)return i==2 end
}end
GameInfo.Religions[0]={Pantheon=true,ReligionType='RELIGION_PANTHEON'}
GameInfo.Religions[2]={Pantheon=false,ReligionType='RELIGION_FROM_ELIMINATED_FOUNDER'}
""")
    facts = asyncio.run(GameState(conn).get_victory_progress())
    assert (facts.religions_founded, facts.religions_max) == (1, 6)


def test_duplicate_civilization_names_do_not_merge_original_capital_observations():
    conn = VictoryConn()
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationShortDescription=function()return 'Egypt' end
PlayerConfigurations[1].GetCivilizationShortDescription=function()return 'Egypt' end
for id=0,1 do
 local cities=Players[id]:GetCities()
 local capital=cities:GetCapitalCity()
 local holds=id==0
 capital.IsOriginalCapital=function()return holds end
 local founder=id;capital.GetOriginalOwner=function()return founder end
 Players[id].GetCities=function()return cities end
end
""")
    facts = asyncio.run(GameState(conn).get_victory_progress())
    players = {p.player_id: p for p in facts.players}
    assert players[0].name != players[1].name
    assert facts.capitals_held[players[0].name] is True and facts.capitals_held[players[1].name] is False


def test_original_capital_must_belong_to_its_founder_regardless_of_current_palace():
    conn = VictoryConn()
    conn.lua.execute("""
local cities=Players[0]:GetCities()
local ours=cities:GetCapitalCity()
ours.IsOriginalCapital=function()return true end
ours.GetOriginalOwner=function()return 0 end
cities.GetCapitalCity=function()return {IsOriginalCapital=function()return false end}end
Players[0].GetCities=function()return cities end
local rivals=Players[1]:GetCities()
local captured=rivals:GetCapitalCity()
captured.IsOriginalCapital=function()return true end
captured.GetOriginalOwner=function()return 2 end
Players[1].GetCities=function()return rivals end
""")
    facts = asyncio.run(GameState(conn).get_victory_progress())
    assert facts.capitals_held == {'Our civilization': True, 'Known rival': False}


def test_equal_demographics_have_same_rank_and_missing_land_is_not_zero():
    for local_id in range(3):
        conn = VictoryConn()
        conn.lua.globals().current = local_id
        conn.lua.execute("""
Game.GetLocalPlayer=function()return current end
Map.GetCityPlots=function()error('land unavailable')end
""")
        facts = asyncio.run(GameState(conn).get_victory_progress())
        assert facts.demographics['GNP'].rank == 1
        assert 'Land' not in facts.demographics


def test_researched_moon_landing_still_requires_completed_satellite():
    conn = VictoryConn()
    conn.lua.execute("""
GameInfo.ProjectPrereqs=function()
 local pending=true
 return function()
  if pending then
   pending=false
   return {ProjectType="PROJECT_LAUNCH_MOON_LANDING",
           PrereqProjectType="PROJECT_LAUNCH_EARTH_SATELLITE",MinimumPlayerInstances=1}
  end
 end
end
listed=false
""")
    state = GameState(conn)
    blocked = run(state.get_victory_progress())
    moon = blocked.space_projects[1]
    assert moon.has_tech and not moon.can_produce and moon.status == "blocked"
    assert "PROJECT_LAUNCH_EARTH_SATELLITE 0/1" in narrate_victory_progress(blocked)
    conn.lua.execute("completed[201]=1;listed=true;ready=true")
    ready = run(state.get_victory_progress())
    assert ready.space_projects[1].status == "ready"
    assert "PROJECT_LAUNCH_EARTH_SATELLITE 0/1" not in narrate_victory_progress(ready)
