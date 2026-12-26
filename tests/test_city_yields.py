"""Read actual generated Lua through GameState with only native adapters faked."""
import asyncio
from functools import lru_cache
import json
from pathlib import Path

from lupa.lua51 import LuaRuntime
import pytest

from civ_api import server
from civ_api import parse_command
from civ_api import GameState
from test_server import make_ctx


@lru_cache
def rationalism_rows():
    cards = json.loads((Path(__file__).resolve().parents[1] / 'civ6_knowledge/rules/economy.json').read_text(encoding='utf-8'))
    # Use the committed rule graph as native adapter input, never the product's
    # predicate implementation. Boundary cases below change the current rows.
    entries = cards['cards']
    card = next(c for c in entries if c['id'] == 'POLICY_RATIONALISM')
    tables = {'Policies': [card['rule']['facts']]}
    for row in card['rule']['related_records']:
        tables.setdefault(row['source_ref']['table'], []).append(row['facts'])
    return tables


class NativeConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.calls = []
        self.output = []
        self.lua.globals().print = lambda row: self.output.append(str(row))
        self.lua.globals().source = self.lua.table_from(rationalism_rows(), recursive=True)
        self.lua.execute('''
function rows(values,field)
 local result={};for i,row in ipairs(values)do result[i]=row;if field then result[row[field]]=row end end
 return setmetatable(result,{__call=function()local i=0;return function()i=i+1;return values[i]end end})
end
GameInfo={};for tab,values in pairs(source)do
 local key=({Policies='PolicyType',Modifiers='ModifierId',DynamicModifiers='ModifierType',Requirements='RequirementId',RequirementSets='RequirementSetId'})[tab]
 GameInfo[tab]=rows(values,key)
end
GameInfo.Policies.POLICY_RATIONALISM.Index=9;GameInfo.Policies.POLICY_RATIONALISM.Hash=109
GameInfo.Yields={};for i,name in ipairs({'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'})do GameInfo.Yields['YIELD_'..name]={Index=i-1}end
GameInfo.DistrictReplaces={}
GameInfo.Districts={[0]={Index=0,DistrictType='DISTRICT_CAMPUS'}}
GameInfo.Buildings=rows({{Index=1,BuildingType='BUILDING_LIBRARY',PrereqDistrict='DISTRICT_CAMPUS'}})
turn=200;population=14;adjacency=3.5;complete=true;pillaged=false;slotted=true;unlocked=true;cityOwner=0;campus=true
Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return turn end}
GameConfiguration={GetValue=function()return 4242 end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return 'CIVILIZATION_SUMERIA'end}}
Locale={Lookup=function(v)return v end}
district={GetOwner=function()return 0 end,GetCity=function()return city end,GetID=function()return 4 end,GetType=function()return 0 end,GetX=function()return 8 end,GetY=function()return 9 end,
 IsComplete=function()return complete end,IsPillaged=function()return pillaged end,
 GetAdjacencyYield=function(_,idx)assert(idx>=0 and idx<=5);return idx==3 and adjacency or 0 end,
 GetYield=function(_,idx)return idx==3 and 12.25 or 0 end}
city={GetID=function()return 65536 end,GetOwner=function()return cityOwner end,GetName=function()return '埃利都|100%\\n本城'end,
 GetPopulation=function()return population end,GetYield=function(_,idx)return idx==3 and 33.125 or 0 end,
 GetGrowth=function()return{GetFoodSurplus=function()return 0 end,GetHappinessNonFoodYieldModifier=function()return 0 end}end,
 GetDistricts=function()return{Members=function()return ipairs(campus and {district} or {})end}end,
 GetBuildings=function()return{HasBuilding=function()return campus end,IsPillaged=function()return pillaged end}end,
 GetBuildingYield=function(_,building,yield)return yield=='YIELD_SCIENCE' and 2 or 0 end,
 GetYieldToolTip=function()return '科技|100%[NEWLINE]来自建筑'end}
Players={[0]={GetCities=function()return{Members=function()return ipairs({city})end}end,
 GetCulture=function()return{GetNumPolicySlots=function()return 2 end,GetSlotPolicy=function(_,s)return slotted and s==0 and 9 or -1 end,
 CanSlotPolicy=function()return unlocked end,IsPolicyUnlocked=function()return unlocked end}end}}
Map={GetPlot=function()return{GetAdjacencyYield=function(_,owner,cid,dist,idx)assert(owner==0 and cid==65536 and dist==0);return idx==3 and adjacency or 0 end}end}
UI={RequestPlayerOperation=function()error('Mutation forbidden')end}
nativeMet={[10]=false,[11]=false}
GameEffects={
 GetModifiers=function()return{10,11}end,
 GetModifierDefinition=function(id)return{Id=id==10 and 'RATIONALISM_BUILDING_YIELDS_HIGH_ADJACENCY' or 'RATIONALISM_BUILDING_YIELDS_HIGH_POP'}end,
 GetModifierOwner=function()return 0 end,GetObjectsPlayerId=function()return 0 end,
 GetModifierActive=function()return true end,
 GetModifierSubjectCount=function(id)return nativeMet[id] and 1 or 0 end,
 GetModifierTrackedObjectCount=function()return 1 end,
 GetModifierSubjects=function(id)if nativeMet[id]then return{20}end end,
 GetModifierTrackedObjects=function()return{20}end,
 GetObjectType=function()return 'LOC_MODIFIER_OBJECT_CITY'end,
 GetObjectName=function()return city:GetName()end,
 GetObjectString=function()return 'City (65536), Owner: 0, Name: '..city:GetName()end,
 GetModifierTrackedOjectRequirementSet=function(id)return id+100 end,
 GetRequirementSetState=function(id)return nativeMet[id-100] and 'Met' or 'NotMet'end,
 GetRequirementSetDefinition=function(id)return{Id=id==110 and 'CAMPUS_HAS_HIGH_ADJACENCY' or 'CITY_HAS_HIGH_POPULATION'}end,
 GetRequirementSetInnerRequirements=function(id)return{id}end,
 GetRequirementDefinition=function(id)return{Id=id==110 and 'REQUIRES_CAMPUS_HAS_HIGH_ADJACENCY' or 'REQUIRES_CITY_HAS_HIGH_POPULATION'}end,
 GetRequirementState=function(id)return nativeMet[id-100] and 'Met' or 'NotMet'end}
''')

    async def execute_write(self, code, timeout=None):
        self.calls.append(code); self.output = []
        self.lua.execute(code)
        return self.output

    execute_read = execute_write


def read(conn=None, **kwargs):
    conn = conn or NativeConn()
    game = GameState(conn)
    return asyncio.run(game.get_city_yields(**kwargs)), game, conn


def test_native_gameinfo_cached_relations_are_not_copied_or_mistaken_for_sql_fields():
    conn=NativeConn();conn.lua.execute("GameInfo.Policies.POLICY_RATIONALISM.PolicyModifiers={nested={}}")
    result,_,_=read(conn,view='structured')
    assert result['status']=='ready' and len(result['modifiers'])==2
    assert result['cached_relations']==[['Policies','POLICY_RATIONALISM','PolicyModifiers']]


@pytest.mark.parametrize('setup',[
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.Inverse=1",
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.Inverse=nil",
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.Reverse=1",
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.Triggered=1",
    "GameInfo.RequirementSets.CITY_HAS_HIGH_POPULATION.RequirementSetType='REQUIREMENTSET_TEST_ANY'",
    "GameInfo.Modifiers.RATIONALISM_BUILDING_YIELDS_HIGH_POP.OwnerRequirementSetId='CITY_HAS_HIGH_POPULATION'",
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.RequirementType='REQUIREMENT_OTHER'",
    "GameInfo.Requirements.REQUIRES_CITY_HAS_HIGH_POPULATION.NewCondition=1",
    "GameInfo.Modifiers.RATIONALISM_BUILDING_YIELDS_HIGH_POP.NewCondition=1",
])
def test_unfamiliar_or_inverse_conditions_remain_visible_and_unknown(setup):
    conn=NativeConn();conn.lua.execute(setup)
    result,_,_=read(conn,view='structured')
    branch=next(m for m in result['modifiers'] if m['modifier_id'].endswith('HIGH_POP'))
    assert branch['comparison_supported'] is False and branch['requirements']
    cond=next(c for c in result['cities'][0]['policy_conditions'] if c['modifier_id'].endswith('HIGH_POP'))
    assert cond['meets_observed_threshold'] is None


@pytest.mark.parametrize('setup',[
    "district.GetAdjacencyYield=function()error('Unavailable')end",
    "district.IsComplete=function()error('Unavailable')end",
    "city.GetPopulation=function()return nil end",
])
def test_unknown_native_facts_are_not_zero_or_confirmed_effects(setup):
    conn=NativeConn();conn.lua.execute(setup)
    result,_,_=read(conn,view='structured')
    assert all(c['native_effect_confirmed'] is not True for c in result['cities'][0]['policy_conditions'])
    assert 'unknown' in read(conn)[0]['report']


def test_absent_campus_differs_from_zero_unfinished_and_pillaged():
    conn=NativeConn();conn.lua.execute('campus=false')
    result,_,_=read(conn,view='structured')
    assert result['cities'][0]['campus_status']=='absent' and result['cities'][0]['districts']==[]
    conn.lua.execute('campus=true;adjacency=0;complete=false;pillaged=true')
    result,_,_=read(conn,view='structured')
    city=result['cities'][0]
    assert city['campus_status']=='unavailable_or_unknown'
    assert city['districts'][0]['adjacency']['YIELD_SCIENCE']==0
    assert city['districts'][0]['complete'] is False and city['districts'][0]['pillaged'] is True


@pytest.mark.parametrize('flag', ['_pending_save','_pending_load','_pending_end_turn'])
def test_pending_preserved_without_game_io(flag):
    conn=NativeConn();game=GameState(conn);setattr(game,flag,True)
    result=asyncio.run(game.get_city_yields())
    assert result['status']=='blocked' and getattr(game,flag) is True and conn.calls==[]


@pytest.mark.parametrize('city_id',[True,-1,'1;bad'])
def test_invalid_target_fails_before_io(city_id):
    conn=NativeConn()
    with pytest.raises(ValueError):read(conn,city_id=city_id)
    assert conn.calls==[]


def test_foreign_city_and_changed_turn_cannot_certify_facts():
    conn=NativeConn();conn.lua.execute('cityOwner=1')
    result,_,_=read(conn,view='structured')
    assert result['status']=='unknown' and result['cities']==[]
    conn=NativeConn();conn.lua.execute('city.GetPopulation=function()turn=turn+1;return 14 end')
    result,_,_=read(conn,view='structured')
    assert result['status']=='unknown' and not result['stable_world_turn']
    assert all(c['meets_observed_threshold'] is None for c in result['cities'][0]['policy_conditions'])


def test_extra_condition_is_collected_instead_of_discarded_or_assumed_true():
    conn=NativeConn();conn.lua.execute('''
GameInfo.RequirementSetRequirements=rows({
 {RequirementSetId='CITY_HAS_HIGH_POPULATION',RequirementId='REQUIRES_CITY_HAS_HIGH_POPULATION'},
 {RequirementSetId='CITY_HAS_HIGH_POPULATION',RequirementId='REQUIRES_CAMPUS_HAS_HIGH_ADJACENCY'},
 {RequirementSetId='CAMPUS_HAS_HIGH_ADJACENCY',RequirementId='REQUIRES_CAMPUS_HAS_HIGH_ADJACENCY'}})
''')
    result,_,_=read(conn,view='structured')
    branch=next(m for m in result['modifiers'] if m['modifier_id'].endswith('HIGH_POP'))
    assert len(branch['requirements'])==2 and branch['comparison_supported'] is False
    assert 'comparison unknown' in read(conn)[0]['report']


def test_missing_rule_table_does_not_become_an_unconditional_bonus():
    conn=NativeConn();conn.lua.execute('GameInfo.Requirements=nil')
    result,_,_=read(conn,view='structured')
    assert result['status']=='unknown' and not result['rules_complete']
    assert all(c['meets_observed_threshold'] is None for c in result['cities'][0].get('policy_conditions',[]))


@pytest.mark.parametrize('line,args',[('city yields',{}),('city yields 65536 --view evidence',{'city_id':65536,'view':'evidence'})])
def test_named_command_crosses_real_schema_and_game_state(line,args):
    from jsonschema import Draft202012Validator
    command=parse_command(line)
    assert command.tool=='get_city_yields' and command.arguments==args and not command.dry_run
    Draft202012Validator(server.mcp._tool_manager.get_tool(command.tool).parameters).validate(args)
    result=json.loads(asyncio.run(server.get_city_yields(make_ctx(game=GameState(NativeConn())),**args)))
    assert result['status']=='ready'


def test_real_stdio_pending_action_is_not_confirmed_by_yield_reader(tmp_path):
    from test_debug_cli import MOVE, run_fake
    _,_,events,_,_=run_fake(tmp_path,MOVE+'city yields\npending\nquit --abandon\n')
    event=next(r for r in events if r['event']=='tool_result' and r['tool']=='get_city_yields')
    value=json.loads(event['result']['content'][0]['text'])
    assert value['status']=='blocked' and value['pending']['action']


@pytest.mark.parametrize('setup',[
    "GameEffects.GetObjectString=function()return 'City (99999), Owner: 0, Name: '..city:GetName()end",
    "GameEffects.GetObjectString=function()return 'City (65536), Owner: 1, Name: '..city:GetName()end",
    "GameEffects.GetObjectString=function()return 'Different format' end",
    "GameEffects.GetObjectType=function()return 'LOC_MODIFIER_OBJECT_UNIT'end",
    "GameEffects.GetObjectName=function()return 'Other city'end",
    "GameEffects.GetModifierTrackedObjectCount=function()return 2 end",
    "GameEffects.GetRequirementSetDefinition=function()return{Id='OTHER_SET'}end",
    "GameEffects.GetRequirementSetInnerRequirements=function(id)return{id,id}end",
    "GameEffects.GetRequirementState=function()return 'Unknown'end",
])
def test_unbound_incomplete_or_conflicting_engine_facts_never_confirm_effects(setup):
    conn=NativeConn();conn.lua.execute(setup)
    result,_,_=read(conn,view='structured')
    assert all(c['native_effect_confirmed'] is None for c in result['cities'][0]['policy_conditions'])


def test_native_and_ui_observation_disagreement_is_visible_not_silently_resolved():
    conn=NativeConn();conn.lua.execute('nativeMet[11]=true')
    result,_,_=read(conn,view='structured')
    assert result['status']=='unknown' and result['errors']
    cond=next(c for c in result['cities'][0]['policy_conditions'] if c['modifier_id'].endswith('HIGH_POP'))
    assert cond['native_conditions_met'] is True and cond['meets_observed_threshold'] is False
    assert cond['native_effect_confirmed'] is None


def test_unselected_policy_needs_only_one_transport_request():
    conn=NativeConn();conn.lua.execute('slotted=false')
    result,_,_=read(conn,view='structured')
    assert result['status']=='ready' and len(conn.calls)==1 and 'engine' not in result


def test_unique_campus_and_its_buildings_count_for_rationalism():
    conn = NativeConn()
    conn.lua.execute("""
GameInfo.Districts[0].DistrictType='DISTRICT_SEOWON'
GameInfo.DistrictReplaces={DISTRICT_SEOWON={ReplacesDistrictType='DISTRICT_CAMPUS'}}
GameInfo.Buildings[1].PrereqDistrict='DISTRICT_SEOWON'
adjacency=4
nativeMet[10]=true
""")
    result, _, _ = read(conn, view='structured')
    city = result['cities'][0]
    assert city['campus_status'] == 'complete'
    assert city['districts'][0]['district_type'] == 'DISTRICT_SEOWON'
    assert city['campus_buildings'][0]['building_type'] == 'BUILDING_LIBRARY'
    branch = next(c for c in city['policy_conditions'] if c['modifier_id'].endswith('HIGH_ADJACENCY'))
    assert branch['observed'] == 4 and branch['meets_observed_threshold'] is True
    assert branch['native_effect_confirmed'] is True


def test_missing_city_cannot_have_complete_policy_or_yield_evidence():
    d, _, _ = read(view="structured", city_id=131072)
    assert d["status"] == "unknown" and not d["native_fields_complete"]
    assert not d["native_conditions_complete"] and d["error"] and d["next_command"] == "city list"
    brief, _, _ = read(city_id=131072)
    assert brief["error"] == d["error"] and brief["next_command"] == "city list"


class DamagedYieldConn(NativeConn):
    def __init__(self, tag, damage):
        super().__init__()
        self.tag, self.damage = tag, damage

    async def execute_write(self, code, timeout=None):
        rows = await super().execute_write(code, timeout)
        row = next((s for s in rows if s.startswith(self.tag+"|")), None)
        if row:
            i = rows.index(row)
            if self.damage == "duplicate":
                rows.insert(i, row)
            elif self.damage == "remove group":
                prefix = "CY_DISTRICT" if self.tag == "CY_DISTRICT" else "CY_BUILDING"
                child = "CY_YIELD" if prefix == "CY_DISTRICT" else "CY_BUILDING_YIELD"
                rows = [s for s in rows if not s.startswith((prefix+"|", child+"|"))]
            else:
                cells = row.split("|")
                index, value = self.damage
                cells[index] = value
                rows[i] = "|".join(cells)
        return rows

    execute_read = execute_write


@pytest.mark.parametrize("tag,damage", [
    ("CY_DISTRICT","remove group"), ("CY_BUILDING","remove group"),
    ("CY_CITY",(4,"-1")), ("CY_CITY",(5,"true")), ("CY_CITY",(6,"nan")),
    ("CY_DISTRICT",(4,"-1")), ("CY_DISTRICT",(6,"1")),
    ("CY_BUILDING_YIELD",(3,"YIELD_UNKNOWN")), ("CY_BUILDING_YIELD",(4,"false")),
    ("CY_BUILDING",(6,"-1")), ("CY_POWER","duplicate"), ("CY_POWER",(2,"-1")), ("CY_POWER",(5,"1")),
    ("CY_CITY_YIELD","duplicate"), ("CY_CITY_YIELD",(3,"nan")), ("CY_BUILDING_YIELD",(5,"false")),
    ("CY_POLICY","duplicate"), ("CY_SCAN","duplicate"), ("CY_RULE_DONE","duplicate"),
    ("CY_POLICY",(4,"1")), ("CY_ROW","duplicate"),
])
def test_missing_groups_or_inconsistent_city_packets_cannot_certify_yields(tag, damage):
    d, _, _ = read(DamagedYieldConn(tag, damage), view="structured")
    assert d["status"] == "unknown" and (d.get("error") or d.get("errors"))
    assert not d.get("native_fields_complete")
    assert not any(c.get("native_effect_confirmed") for city in d["cities"] for c in city.get("policy_conditions", []))


@pytest.mark.parametrize("tag,damage", [
    ("CY_ENGINE_MOD", "duplicate"), ("CY_ENGINE_SET", "duplicate"), ("CY_ENGINE_SCAN", "duplicate"),
    ("CY_ENGINE_MOD", (4, "22")), ("CY_ENGINE_MOD", (5, "0")),
    ("CY_ENGINE_OBJECT", (3, "LOC_MODIFIER_OBJECT_UNIT")), ("CY_ENGINE_OBJECT", (5, "City (1), Owner: 0, Name: other")),
    ("CY_ENGINE_SET", (3, "~")), ("CY_ENGINE_REQUIREMENT", (3, "-1")),
])
def test_conflicting_requirement_instance_evidence_does_not_certify_a_policy_bonus(tag, damage):
    d, _, _ = read(DamagedYieldConn(tag, damage), view="structured")
    assert d["status"] == "unknown" and not d["native_conditions_complete"]


@pytest.mark.parametrize("setup", [
    "city.GetPopulation=function()cityOwner=1;return 14 end",
    "city.GetPopulation=function()city.GetID=function()return 131072 end;return 14 end",
    "city.GetBuildings=function()return {HasBuilding=function()return nil end}end",
    "city.GetBuildings=function()return {HasBuilding=function()return 0 end,IsPillaged=function()return false end}end",
    "GameEffects.GetModifiers=function()return {[1]=10,[2]=11,[9]=10}end",
])
def test_native_yield_scan_cannot_drop_a_changed_city_building_or_modifier(setup):
    conn = NativeConn()
    conn.lua.execute(setup)
    d, _, _ = read(conn, view="structured")
    assert d["status"] == "unknown" and not d["native_conditions_complete"]


def test_corrupt_native_world_evidence_cannot_be_overridden_by_a_clean_final_read():
    class Mixed(NativeConn):
        async def execute_read(self, code, timeout=None):
            rows = await super().execute_read(code, timeout)
            return [s.replace("4242", "4243") if s.startswith("TURN_WORLD_SEEN|") else s for s in rows]
    d, _, _ = read(Mixed(), view="structured")
    assert d["status"] == "unknown" and d["stable_world_turn"] is False
    assert all(c["native_effect_confirmed"] is None for c in d["cities"][0]["policy_conditions"])


@pytest.mark.parametrize("change", [
    "district.GetOwner=function()return 1 end",
    "district.GetOwner=nil",
    "district.GetCity=function()return {GetOwner=city.GetOwner,GetID=function()return 131072 end} end",
    "district.GetYield=function()district.GetOwner=function()return 1 end;return 12 end",
])
def test_foreign_district_cannot_certify_city_output_or_policy_conditions(change):
    conn = NativeConn()
    conn.lua.execute(change)
    report, _, _ = read(conn, view="structured")
    city, = report["cities"]
    site, = city["districts"]
    assert report["status"] == "unknown" and not report["scan_complete"]
    assert any("DISTRICT_OWNERSHIP_UNKNOWN" in error["error"] for error in report["errors"])
    assert all(site[key]["YIELD_SCIENCE"] is None for key in ("adjacency", "plot_adjacency", "yields"))
    assert all(condition["native_effect_confirmed"] is None for condition in city["policy_conditions"])
    assert city["buildings"][0]["yields"]["YIELD_SCIENCE"] == 2


def lab_city():
    conn = NativeConn()
    conn.lua.execute("""
population=16; adjacency=8; nativeMet[10]=true; nativeMet[11]=true
Map.GetPlot=function()return {GetAdjacencyYield=function(_,me,id,kind,idx)return idx==3 and 4 or 0 end}end
GameInfo.Buildings=rows({
 {Index=1,BuildingType='BUILDING_LIBRARY',PrereqDistrict='DISTRICT_CAMPUS'},
 {Index=2,BuildingType='BUILDING_UNIVERSITY',PrereqDistrict='DISTRICT_CAMPUS'},
 {Index=3,BuildingType='BUILDING_RESEARCH_LAB',PrereqDistrict='DISTRICT_CAMPUS'}})
GameInfo.Buildings_XP2=rows({{BuildingType='BUILDING_RESEARCH_LAB',RequiredPower=3}},'BuildingType')
GameInfo.Building_YieldChangesBonusWithPower=rows({
 {BuildingType='BUILDING_RESEARCH_LAB',YieldType='YIELD_SCIENCE',YieldChange=5}})
buildingPillaged={}
city.GetBuildings=function()return {HasBuilding=function()return true end,
 IsPillaged=function(_,idx)return buildingPillaged[idx]==true end}end
city.GetBuildingYield=function(_,idx,key)return key=='YIELD_SCIENCE' and ({6,12,16})[idx] or 0 end
city.GetYield=function(_,idx)return ({24,31,11,92,8,5})[idx+1] end
city.GetYieldToolTip=function(_,idx)return 'source|'..idx end
city.GetGrowth=function()return {GetFoodSurplus=function()return 12 end,
 GetHappinessNonFoodYieldModifier=function()return 20 end}end
power={GetRequiredPower=function()return 3 end,GetFreePower=function()return 0 end,
 GetTemporaryPower=function()return 0 end,IsFullyPowered=function()return true end,
 IsFullyPoweredByActiveProject=function()return true end}
city.GetPower=function()return power end
""")
    return conn


def test_actual_building_yields_already_include_bonuses_and_project_power():
    conn = lab_city()
    result, _, _ = read(conn, view='evidence')
    city, = result['cities']
    lab = city['buildings'][2]
    assert city['power'] == dict(free=0, temporary=0, required=3, fully_powered=True, by_project=True)
    assert lab['required_power'] == 3 and lab['bonus_with_power'] == {'YIELD_SCIENCE': 5}
    assert lab['power_bonus_status'] == 'powered' and lab['yields']['YIELD_SCIENCE'] == 16
    assert city['campus_building_science'] == 34
    assert city['rationalism_active_percent'] == 100
    assert city['districts'][0]['adjacency']['YIELD_SCIENCE'] == 8
    assert city['districts'][0]['plot_adjacency']['YIELD_SCIENCE'] == 4
    assert city['yields']['YIELD_SCIENCE'] == city['science'] == 92
    assert city['happiness_nonfood_yield_percent'] == 20
    assert city['yield_tooltips']['YIELD_PRODUCTION'] == 'source|1'
    assert city['science_tooltip'] == 'source|3'


def test_pillaged_campus_has_no_target_even_if_the_policy_condition_is_met():
    conn = lab_city()
    conn.lua.execute("pillaged=true;buildingPillaged={true,true,true}")
    city, = read(conn, view='structured')[0]['cities']
    assert city['campus_building_science'] == 0
    assert city['rationalism_active_percent'] == city['rationalism_threshold_percent'] == 0
    assert city['buildings'][2]['power_bonus_status'] == 'pillaged'
    assert all(c['native_conditions_met'] for c in city['policy_conditions'])
    conn.lua.execute("city.GetBuildingYield=function()return 0 end")
    report = read(conn)[0]['report']
    assert 'native all six yields 0' in report and 'intact campus buildings 0 science' in report


def test_power_bonus_uses_live_rules_and_excludes_only_damaged_buildings():
    conn = lab_city()
    conn.lua.execute("""
buildingPillaged[2]=true
power.IsFullyPowered=function()return false end
power.IsFullyPoweredByActiveProject=function()return false end
GameInfo.Building_YieldChangesBonusWithPower[1].YieldChange=7
city.GetBuildingYield=function(_,idx,key)return key=='YIELD_SCIENCE' and ({6,0,6})[idx] or 0 end
""")
    city, = read(conn, view='structured')[0]['cities']
    assert city['campus_building_science'] == 12
    lab = city['buildings'][2]
    assert lab['bonus_with_power'] == {'YIELD_SCIENCE': 7}
    assert lab['power_bonus_status'] == 'unpowered'
    assert 'unpowered' in read(conn)[0]['report']
    conn.lua.execute("city.GetPower=nil")
    result = read(conn, view='structured')[0]
    assert result['status'] == 'unknown'
    assert result['cities'][0]['buildings'][2]['power_bonus_status'] == 'unknown'


@pytest.mark.parametrize('building,district,kind,demand,bonus', [
    ('BUILDING_RESEARCH_LAB', 'DISTRICT_CAMPUS', 'YIELD_SCIENCE', 3, 5),
    ('BUILDING_FACTORY', 'DISTRICT_INDUSTRIAL_ZONE', 'YIELD_PRODUCTION', 2, 3),
])
def test_unpowered_building_reports_observed_yield_and_separate_power_rule(building, district, kind, demand, bonus):
    conn = lab_city()
    conn.lua.execute(f"""
slotted=false
GameInfo.Districts[0].DistrictType='{district}'
GameInfo.Buildings=rows({{{{Index=3, BuildingType='{building}',PrereqDistrict='{district}'}}}})
GameInfo.Buildings_XP2=rows({{{{BuildingType='{building}',RequiredPower={demand}}}}},'BuildingType')
GameInfo.Building_YieldChangesBonusWithPower=rows({{{{BuildingType='{building}',YieldType='{kind}',YieldChange={bonus}}}}})
power.GetRequiredPower=function()return {demand} end
power.IsFullyPowered=function()return false end
power.IsFullyPoweredByActiveProject=function()return false end
city.GetBuildingYield=function(_,idx,key)return key=='{kind}' and 3 or 0 end
""")
    result = read(conn, view='evidence')[0]
    city, = result['cities']
    current, = city['buildings']
    assert current['power_bonus_status'] == 'unpowered'
    assert current['yields'][kind] == 3 and current['bonus_with_power'] == {kind: bonus}
    assert city['rationalism_active_percent'] == 0
    assert all(c['native_effect_confirmed'] is None for c in city['policy_conditions'])
    assert city['rationalism_threshold_percent'] == (100 if district == 'DISTRICT_CAMPUS' else 0)
    assert building in read(conn)[0]['report']


@pytest.mark.parametrize('change', [
    'district.IsPillaged=nil',
    'city.GetPopulation=function()turn=turn+1;return 16 end',
    'city.GetBuildings=function()return {HasBuilding=function()return true end}end',
])
def test_uncertain_district_building_or_turn_cannot_prove_a_bonus(change):
    conn = lab_city()
    conn.lua.execute(change)
    city, = read(conn, view='structured')[0]['cities']
    assert city['campus_building_science'] is None
    assert city['rationalism_active_percent'] is None
    assert city['buildings'][2]['power_bonus_status'] == 'unknown'
