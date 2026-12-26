"""Great Engineer lifecycle through public GameState and generated Lua, offline only."""
import asyncio
import pytest
from civ_api import GameState


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('getter', [
    "error('unavailable')", 'return nil', 'return -1', 'return 0/0',
    'return math.huge', 'return 1.5', "return '2'", 'return true',
])
def test_unknown_engineer_charge_count_preserves_advice_and_reports_unknown(getter):
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection

    conn = connection()
    conn.lua.execute('''
GameInfo.Units[20].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE={Index=4,DistrictType='DISTRICT_INDUSTRIAL_ZONE'}
unit:GetGreatPerson().GetActionCharges=function() ''' + getter + ''' end
''')
    result = asyncio.run(GameState(conn).get_gp_advisor(5))
    assert result.charges == -1
    assert 'charges unknown' in narrate_gp_advisor(result)


def test_known_zero_engineer_charges_are_reported_separately_from_unknown():
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection

    conn = connection()
    conn.lua.execute('''
GameInfo.Units[20].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE={Index=4,DistrictType='DISTRICT_INDUSTRIAL_ZONE'}
unit:GetGreatPerson().GetActionCharges=function()return 0 end
''')
    result = asyncio.run(GameState(conn).get_gp_advisor(5))
    assert result.charges == 0
    assert '[0 charge(s)]' in narrate_gp_advisor(result)
    assert 'charges unknown' not in narrate_gp_advisor(result)


def test_wonder_advice_lists_unfinished_sites_even_without_industrial_zone():
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection

    conn = connection()
    conn.lua.execute("""
GameInfo.Units[20].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER',
 ActionRequiresIncompleteWonder=1}}
local gp=unit:GetGreatPerson()
gp.GetIndividual=function()return 42 end
gp.GetActivationHighlightPlots=function()return {8} end
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE={DistrictType='DISTRICT_INDUSTRIAL_ZONE'}
GameInfo.Districts[0].DistrictType='DISTRICT_WONDER'
GameInfo.Districts.DISTRICT_WONDER=GameInfo.Districts[0]
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Map.GetPlotByIndex=function(i)return {GetIndex=function()return i end,
 GetX=function()return i end,GetY=function()return 9 end,
 IsWonderComplete=function()return i==10 end}end
Map.GetPlot=function(x,y)return Map.GetPlotByIndex(x) end
function site(x)return setmetatable({GetX=function()return x end},{__index=district})end
city.GetDistricts=function()return {Members=function()return ipairs({site(8),site(9),site(10)})end}end
""")
    report = asyncio.run(GameState(conn).get_gp_advisor(65541))
    assert report.target_district == 'DISTRICT_WONDER'
    assert report.cities_known and report.activation_plots == [(8, 9)]
    assert [(s.district_x, s.can_activate) for s in report.cities] == [(8, True), (9, False)]
    assert 'unfinished wonder' in narrate_gp_advisor(report).lower()


def engineer():
    from test_unit_effect_confirmation import EffectConn

    conn = EffectConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'}}
GameInfo.GreatPersonIndividuals={[42]={Index=42,GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER',
 ActionRequiresIncompleteWonder=true,ActionCharges=2}}
city.owner=0
GameInfo.Buildings={[4]={BuildingType='BUILDING_PYRAMIDS',Index=4,Hash=19,IsWonder=true}}
progress,complete,built,wonder,head,cost=20.5,false,false,4,19,500
Map.GetPlot=function(x,y) assert(x==19 and y==17)
 return {GetX=function()return x end,GetY=function()return y end,GetOwner=function()return 0 end,
  GetWonderType=function()return wonder end,IsWonderComplete=function()return complete end} end
Cities={GetPlotPurchaseCity=function()return city end}
city.GetBuildings=function()return {HasBuilding=function(_,idx)assert(idx==4);return built end}end
city.GetBuildQueue=function()return {
 GetCurrentProductionTypeHash=function()return head end,
 GetBuildingCost=function(_,idx)assert(idx==4);return cost end,
 GetBuildingProgress=function(_,idx)assert(idx==4);return progress end}end
local apply=applyEffect
function applyEffect(op)
 apply(op)
 if after then after() end
end
""")
    return conn


def activate(game):
    return asyncio.run(game.activate_great_person(196608))


def test_engineer_two_uses_measure_distinct_progress_then_completion_after_queue_switch():
    conn = engineer()
    game = GameState(conn)
    conn.lua.execute('after=function() progress=130.75 end')
    first = activate(game)
    assert first.startswith('GP_ACTIVATED|') and 'charges_remaining:1' in first
    assert 'wonder:BUILDING_PYRAMIDS city:65539 progress:20.5->130.75' in first
    conn.lua.execute('turn=42;after=function() complete=true;built=true;head=0;progress=0 end')
    last = activate(game)
    assert 'charges_remaining:0' in last
    assert 'wonder:BUILDING_PYRAMIDS city:65539 completed' in last
    assert conn.lua.eval('units[196608]==nil and #submissions==2')
    assert 'UNIT_EFFECT_REFUSED' in activate(game)
    assert conn.lua.eval('#submissions') == 2


@pytest.mark.parametrize('change', [
    'city.id=131075', 'city.owner=1', 'wonder=5', 'head=99', 'cost=600',
    'progress=20.5', 'progress=nil', 'complete=true', 'built=true', 'progress=math.huge',
])
def test_ambiguous_wonder_result_keeps_confirmed_activation_without_claiming_gain(change):
    conn = engineer()
    conn.lua.execute('after=function() progress=140;' + change + ' end')
    game = GameState(conn)
    result = activate(game)
    assert result.startswith('GP_ACTIVATED|') and 'charges_remaining:1' in result
    assert 'wonder_effect:unknown' in result and 'progress:' not in result and 'completed' not in result
    assert game.pending_action_summary is None and conn.lua.eval('#submissions') == 1


def test_engineer_waits_for_activation_even_when_progress_has_increased():
    conn = engineer()
    conn.lua.execute('deferred=true')
    game = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(game)
    conn.lua.execute('progress=120')
    assert 'OUTCOME_UNKNOWN' in activate(game)
    conn.lua.execute('applyEffect(30)')
    assert 'progress:20.5->120' in activate(game)
    assert conn.lua.eval('#submissions') == 1


def test_engineer_non_wonder_effect_never_claims_production_on_same_tile():
    conn = engineer()
    conn.lua.execute('GameInfo.GreatPersonIndividuals[42].ActionRequiresIncompleteWonder=0;'
                     'after=function()progress=100 end')
    result = activate(GameState(conn))
    assert result.startswith('GP_ACTIVATED|') and 'rewards not measured' in result
    assert 'wonder' not in result


@pytest.mark.parametrize('problem', ['u.charges=0', 'u.allowed=false', 'u.id=262144'])
def test_engineer_cannot_use_wonder_target_to_bypass_native_preconditions(problem):
    conn = engineer()
    conn.lua.execute(problem)
    assert 'UNIT_EFFECT_REFUSED' in activate(GameState(conn))
    assert conn.lua.eval('#submissions') == 0


def test_lost_reply_and_additional_engineer_charge_do_not_double_spend():
    from civ_api import server
    from test_server import make_ctx

    conn = engineer()
    conn.lua.execute('u.charges=3;after=function()progress=110 end')
    conn.lose_reply = True
    ctx = make_ctx(game=GameState(conn))
    first = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'OUTCOME_UNKNOWN' in first
    result = asyncio.run(server.unit_action(ctx, 196608, 'activate'))
    assert 'charges_remaining:2' in result and 'progress:20.5->110' in result
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'turn=42;applyEffect(30)', 'u.individual=43;applyEffect(30)',
    'removeUnit()', 'u.charges=1;Events.UnitRemovedFromMap.Fire(0,196608)',
])
def test_changed_scope_or_missing_event_cannot_certify_engineer_production(change):
    conn = engineer()
    conn.lua.execute('deferred=true')
    game = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in activate(game)
    conn.lua.execute('progress=120;' + change)
    assert 'OUTCOME_UNKNOWN' in activate(game)
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup', [
    'Map.GetPlot=nil', 'progress=nil', 'complete=true;built=true', 'city.owner=1',
    'head=0', 'wonder=-1',
])
def test_unavailable_wonder_baseline_cannot_claim_later_completion(setup):
    conn = engineer()
    conn.lua.execute(setup + ';after=function() complete=true;built=true;city.owner=0;wonder=4 end')
    result = activate(GameState(conn))
    assert result.startswith('GP_ACTIVATED|') and 'wonder_effect:unknown' in result
    assert 'completed' not in result and conn.lua.eval('#submissions') == 1
