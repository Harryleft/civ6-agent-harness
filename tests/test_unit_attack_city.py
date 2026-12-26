"""Unit attacks must bind a visible hostile city even without a garrison."""

import asyncio

import pytest

from test_attack_mode_lua import AttackConn, state_for


class SiegeConn(AttackConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
ComponentType={UNIT=0,DISTRICT=2};CombatVisType={ATTACKER=0,DEFENDER=1}
local function event()
 local handlers={}
 return {Add=function(h) handlers[h]=true end,Remove=function(h) handlers[h]=nil end,
 Fire=function(...) for h in pairs(handlers) do h(...) end end}
end
Events={CombatVisEnd=event(),UnitRemovedFromMap=event()}
UnitOperationTypes.MOVE_TO=1;UnitOperationTypes.RANGE_ATTACK=2;UnitOperationTypes.AIR_ATTACK=3
allowed[1],allowed[2],allowed[3]=true,true,true
cityOwner,cityID,cityHP,wallHP=2,65536,200,100
city={GetOwner=function() return cityOwner end,GetID=function() return cityID end,
 GetName=function() return 'Uppsala' end,GetX=function() return 19 end,
 GetY=function() return 16 end,GetComponentID=function() return {player=cityOwner,id=65536,type=1} end}
center={GetOwner=function() return cityOwner end,GetID=function() return 7 end,
 GetType=function() return 0 end,GetX=function() return 19 end,GetY=function() return 16 end,
 GetComponentID=function() return {player=cityOwner,id=7,type=2} end,
 GetDefenseStrength=function() return 60 end,
 GetMaxDamage=function(_,kind) return kind==1 and 100 or 200 end,
 GetDamage=function(_,kind) return kind==1 and 100-wallHP or 200-cityHP end}
DefenseTypes={DISTRICT_GARRISON=0,DISTRICT_OUTER=1}
GameInfo.Districts={DISTRICT_CITY_CENTER={Index=0},[0]={DistrictType='DISTRICT_CITY_CENTER'}}
city.GetDistricts=function() return {Members=function()
 local seen=false;return function() if not seen then seen=true;return 7,center end end
end} end
CityManager.GetCityAt=function(px,py) if px==19 and py==16 then return city end end
Map.GetUnitsAt=function() return nil end
Players[2].GetCities=function() return {FindID=function(_,id) if id==65536 then return city end end} end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);moves=0;attacks=attacks-1;wallHP=wallHP-30
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=cityOwner,componentID=7}})
end
CombatManager.IsAttackChangeWarState=function() return nil end
CombatManager.SimulateAttackInto=function(actor,mode,px,py)
 return {attacker={id=actor},defender={id=center:GetComponentID()}}
end
''')


@pytest.mark.parametrize("setup,submitted", [("", True), ("attacks=0", False), ("allowed[3]=false", False)])
def test_air_strike_on_city_with_no_movement_needs_attacks_and_native_permission(setup, submitted):
    conn = SiegeConn()
    conn.lua.execute("unitInfo.Domain='DOMAIN_AIR';unitInfo.UnitType='UNIT_BOMBER';moves=0;" + setup)
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert ("UNIT_CITY_ATTACK_CONFIRMED" in result) == submitted, result
    assert [op for op, _ in conn.operations] == ([3] if submitted else [])


def test_absent_air_operation_never_substitutes_a_ranged_city_strike():
    conn = SiegeConn()
    conn.lua.execute("unitInfo.Domain='DOMAIN_AIR';unitInfo.UnitType='UNIT_BOMBER';UnitOperationTypes.AIR_ATTACK=nil")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert not conn.operations and state.pending_action_summary is None
    assert 'OPERATION_UNKNOWN' in result


def terminal_capture_conn():
    """Native T237 pattern: a sea capture ends the game before final entry."""
    conn = SiegeConn()
    conn.lua.execute('''
unitInfo.Domain='DOMAIN_SEA';unitInfo.RangedCombat=0;unitInfo.Range=0;wallHP=0;cityHP=0
winner,selector=-1,-77
Game.GetWinningTeam=function() return winner,selector end
GameInfo.Victories={[-77]={VictoryType='VICTORY_CONQUEST'}}
Players[0].GetTeam=function() return 7 end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);moves=0;attacks=0
 cityOwner=0;cityID=262144;wallHP=100;cityHP=200;winner=7
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
 if capture_change then capture_change() end
end
''')
    return conn


def city_roster_conn():
    conn = SiegeConn()
    conn.lua.execute('''
unitInfo.UnitType='UNIT_BOMBARD';unitInfo.RangedCombat=0;unitInfo.Bombard=55
unit.GetName=function() return 'Bombard' end
unit.GetBuildCharges=function() return 0 end
unit.GetGreatPerson=function() return nil end
unit.GetMaxMoves=function() return 2 end
Map.GetPlotDistance=function(_,_,tx,ty) if tx==19 and ty==16 then return 1 end return 99 end
''')
    return conn


@pytest.mark.parametrize('defenses', ['wallHP=100;cityHP=200', 'wallHP=0;cityHP=200', 'wallHP=100;cityHP=0'])
def test_ungarrisoned_hostile_city_is_advertised_with_separate_defense_pools(defenses):
    conn = city_roster_conn()
    conn.lua.execute(defenses)
    targets = asyncio.run(state_for(conn).get_units())[0].targets
    wall, garrison = conn.lua.eval('wallHP'), conn.lua.eval('cityHP')
    assert targets == [f'DISTRICT_CITY_CENTER@19,16(wall:{wall},garrison:{garrison},owner:2,id:65536)']
    assert conn.operations == []


@pytest.mark.parametrize('setup', [
    'allowed[2]=false', 'UnitManager.CanStartOperation=function() return nil end',
    'UnitManager.CanStartOperation=function() error("unknown") end',
    'wallHP=0;cityHP=0', 'center.GetDamage=function() return nil end',
    'cityOwner=0', 'atPeace=true', 'PlayersVisibility[0].IsVisible=function() return false end',
])
def test_city_advice_needs_native_permission_visibility_and_readable_defenses(setup):
    conn = city_roster_conn()
    conn.lua.execute(setup)
    assert asyncio.run(state_for(conn).get_units())[0].targets == []
    assert conn.operations == []


@pytest.mark.usefixtures('fast_action_confirmation')
def test_city_range_unknown_is_distinct_from_proven_out_of_range():
    conn = city_roster_conn()
    conn.lua.execute('unit.GetRange=nil')
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'ATTACK_RANGE_UNKNOWN' in result, result
    assert conn.operations == [] and state.pending_action_summary is None


def test_air_city_advice_does_not_substitute_ranged_operation_for_missing_enum():
    conn = city_roster_conn()
    conn.lua.execute('unitInfo.Domain="DOMAIN_AIR";UnitOperationTypes.AIR_ATTACK=nil')
    assert asyncio.run(state_for(conn).get_units())[0].targets == []
    assert conn.checks == [] and conn.operations == []


@pytest.mark.usefixtures('fast_action_confirmation')
def test_terminal_capture_latches_result_conflict_even_when_city_health_is_unknown():
    conn = terminal_capture_conn()
    conn.lua.execute('''
nativeDamage=center.GetDamage
Game.GetWinningTeam=function()
 if winner>=0 then center.GetDamage=function() return nil end end
 return winner,selector
end
''')
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    conn.lua.execute('winner=2;Game.GetWinningTeam=function() return winner,selector end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute('winner=7;center.GetDamage=nativeDamage')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


@pytest.mark.parametrize('setup', [
    'cityOwner=0', 'atPeace=true', 'PlayersVisibility[0].IsVisible=function() return false end',
    'moves=0', 'attacks=0', 'distance=3', 'allowed[2]=false',
    'Events.CombatVisEnd=nil', 'CombatManager.SimulateAttackInto=function() return nil end',
    'CombatManager.SimulateAttackInto=function(a) return {attacker={id=a},defender={id=enemy:GetComponentID()}} end',
    'CombatManager.IsAttackChangeWarState=function() return {3} end',
    'center.GetDamage=function() return nil end',
])
@pytest.mark.usefixtures('fast_action_confirmation')
def test_city_preflight_refusals_never_submit(setup):
    conn = SiegeConn()
    conn.lua.execute(setup)
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert result.startswith('Error:'), result
    assert conn.operations == [] and state.pending_action_summary is None


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('ranged', [False, True], ids=['melee', 'ranged'])
def test_explicit_native_city_attack_refusal_remains_pending_despite_damage_and_event(ranged):
    conn = SiegeConn()
    if not ranged:
        conn.lua.execute('unitInfo.RangedCombat=0;unitInfo.Range=0')
    conn.lua.execute('local request=UnitManager.RequestOperation;UnitManager.RequestOperation=function(...) request(...);return false end')
    state = state_for(conn)
    for _ in range(2):
        result = asyncio.run(state.attack_unit(8, 19, 16))
        assert 'OUTCOME_UNKNOWN' in result, result
        assert result.outcome['status'] == 'unknown'
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('removal', ['0,unit:GetID()', 'nil,unit:GetID()', '0,nil', '2,unit:GetID()', '0,7'])
def test_exact_attacker_removal_confirms_failed_assault_without_claiming_capture(removal):
    conn = SiegeConn()
    conn.lua.execute('''
unitInfo.RangedCombat=0;unitInfo.Range=0
UnitManager.GetUnit=function() if not dead then return unit end end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);moves=0;attacks=0;dead=true
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
 Events.UnitRemovedFromMap.Fire(REMOVAL)
end
'''.replace('REMOVAL', removal))
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    if removal != '0,unit:GetID()':
        assert 'OUTCOME_UNKNOWN' in result and state.pending_action_summary is not None
        conn.lua.execute('Events.UnitRemovedFromMap.Fire(0,unit:GetID())')
        result = asyncio.run(state.attack_unit(8, 19, 16))
    assert 'UNIT_CITY_ATTACK_CONFIRMED' in result and 'owner:2->2' in result, result
    assert 'attacker_hp:100->0' in result and state.pending_action_summary is None
    assert len(conn.operations) == 1
