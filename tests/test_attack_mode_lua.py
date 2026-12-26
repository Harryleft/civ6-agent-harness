"""GameState runs real Lua; native capabilities, eligibility and combat are isolated."""
import asyncio

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, lua


class AttackConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.operations = []
        self.previews = []
        self.checks = []
        native = self.lua.globals()
        native.print = lambda row: self.rows.append(str(row))
        native.record_operation = lambda op, params: self.operations.append((op, dict(params)))
        native.record_preview = self.previews.append
        native.record_check = lambda op, param_type: self.checks.append((op, param_type))
        self.lua.execute('''
x,y,moves,attacks,enemyHP = 20,16,2,1,6
onlyMove,genericAllowed = false,false
allowed = {move=true,range=false,air=false}
ComponentType={UNIT=0};CombatVisType={ATTACKER=0,DEFENDER=1}
Events={CombatVisEnd={Add=function(f) onCombat=f end,Remove=function(f) if onCombat==f then onCombat=nil end end}}
Game = {GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return 113 end}
GameConfiguration = {GetValue=function() return 719665280 end}
PlayerConfigurations = {[0]={GetCivilizationTypeName=function() return 'CIVILIZATION_SUMERIA' end}}
Locale = {Lookup=function(value) return value end}
UI = {IsGameCoreBusy=function() return false end}
unitInfo = {UnitType='UNIT_CROSSBOWMAN',Domain='DOMAIN_LAND',Combat=30,RangedCombat=40,Bombard=0,Range=2}
enemyInfo = {UnitType='UNIT_SWEDEN_CAROLEAN',Combat=55}
GameInfo = {Units={[1]=unitInfo,[2]=enemyInfo},Districts={}}
local function component(owner,id) return {player=owner,id=id,type=0} end
unit = {
    GetOwner=function() return 0 end,GetID=function() return 1245192 end,
    GetType=function() return 1 end,GetX=function() return x end,GetY=function() return y end,
    GetMovesRemaining=function() return moves end,GetAttacksRemaining=function() return attacks end,
    GetMaxDamage=function() return 100 end,GetDamage=function() return 0 end,
    IsDead=function() return false end,IsDelayedDeath=function() return false end,
    HasMovedIntoZOC=function() return movedIntoZOC==true end,
    GetComponentID=function() return component(0,1245192) end,
    GetCombat=function() return unitInfo.Combat end,
    GetRangedCombat=function() return unitInfo.RangedCombat end,
    GetBombardCombat=function() return unitInfo.Bombard end,
    GetRange=function() return unitInfo.Range end,
}
enemy = {
    GetOwner=function() return 2 end,GetID=function() return 5111813 end,
    GetType=function() return 2 end,GetX=function() return 19 end,GetY=function() return 16 end,
    GetMaxDamage=function() return 100 end,GetDamage=function() return 100-enemyHP end,
    GetComponentID=function() return component(2,5111813) end,
}
local function objects(value)
    return function() local done=false;return function() if not done then done=true;return value end end end
end
local function members(value)
    return function() local done=false;return function() if not done then done=true;return 1,value end end end
end
local function player(value)
    return {IsAlive=function() return true end,
        GetUnits=function() return {Members=members(value),FindID=function() return value end} end,
        GetCities=function() return {Members=function() return function() end end} end,
        GetDiplomacy=function() return {IsAtWarWith=function() return atPeace~=true end} end}
end
Players = {[0]=player(unit),[2]=player(enemy)}
PlayersVisibility = {[0]={IsVisible=function() return true end,IsUnitVisible=function()return true end}}
Map = {
    GetPlotDistance=function() return distance or 1 end,
    GetPlot=function() return {GetIndex=function() return 1 end} end,
    GetUnitsAt=function() return {Units=objects(enemy)} end,
}
UnitOperationTypes = {MOVE_TO='move',RANGE_ATTACK='range',AIR_ATTACK='air',PARAM_X='x',PARAM_Y='y',PARAM_MODIFIERS='modifiers'}
UnitOperationMoveModifiers = {ATTACK=7}
UnitManager = {
    GetUnit=function() return unit end,
    CanStartOperation=function(_,op,unused,params)
        record_check(op,type(params))
        if type(params)~='table' then return genericAllowed end
        return allowed[op]==true
    end,
    RequestOperation=function(_,op,params)
        record_operation(op,params)
        moves=moves-1
        if onlyMove then x=21 else attacks=attacks-1;enemyHP=enemyHP-5 end
    end,
}
local function plot(px,py)
    return {GetIndex=function() return px+1000*py end,
            GetX=function() return px end,GetY=function() return py end}
end
Map.GetPlot=function(px,py) return plot(px,py) end
Map.GetPlotByIndex=function(index) return plot(index%1000,math.floor(index/1000)) end
UnitManager.GetMoveToPathEx=function(u,destination)
    return {plots={u:GetX()+1000*u:GetY(),destination},turns={1,arrivalTurn or 1}}
end
CityManager = {GetCityAt=function() return nil end}
CombatTypes = {RANGED='Ranged',BOMBARD='Bombard'}
CombatResultParameters = {ATTACKER='attacker',DEFENDER='defender',ID='id',COMBAT_STRENGTH='strength',STRENGTH_MODIFIER='modifier',DAMAGE_TO='damage'}
local function simulate(attackerID,defenderID,mode)
    record_preview(mode or 'Melee')
    return {attacker={id=attackerID,strength=50,modifier=0,damage=0},
            defender={id=defenderID,strength=55,modifier=0,damage=5}}
end
CombatManager = {SimulateAttackVersus=simulate}
''')
        self.stop_ambiguous_read = False

    async def execute_write(self, code):
        self.rows.clear()
        self.lua.execute(code)
        if self.stop_ambiguous_read and any(row.startswith('ATTACKER|') for row in self.rows):
            raise ConnectionError('confirmation interrupted after native execution')
        return [row for row in self.rows if row != '---END---']


def state_for(conn):
    state = GameState(conn)
    async def no_popup_context():
        return ''
    state.dismiss_popup = no_popup_context
    return state


@pytest.mark.parametrize("change", [
    "Events.CombatVisEnd.Add=function() return false end",
    "Events.CombatVisEnd.Add=function() error('unavailable') end",
    "Events.CombatVisEnd=nil",
])
def test_missing_combat_observer_prevents_submission(change):
    conn = AttackConn()
    conn.lua.execute("allowed.range=true;" + change)
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "ATTACK_OBSERVER_UNAVAILABLE" in result
    assert not conn.operations and state.pending_action_summary is None


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("actor", [8, 1245192])
@pytest.mark.parametrize("change", ["__civmcpUnitAttack.x=18", "__civmcpUnitAttack.invalid=true"])
def test_conflicting_combat_record_prevents_hp_and_counter_confirmation(actor, change):
    conn = AttackConn()
    conn.lua.execute("allowed.range=true;local send=UnitManager.RequestOperation;"
                     "UnitManager.RequestOperation=function(...) send(...);" + change + " end")
    state = state_for(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(actor, 19, 16))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(actor, 19, 16))
    assert len(conn.operations) == 1


def test_retaliation_and_zero_observed_target_damage_are_distinct():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.RangedCombat=0
UnitManager.RequestOperation=function(_,op,params)
    record_operation(op,params);attacks=0
    unit.GetDamage=function() return 32 end
end
""")
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "attacker_hp:100->68" in result and "damage dealt:0" in result


def test_native_refusal_does_not_prove_line_of_sight_was_blocked():
    conn = AttackConn()
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "RANGED_TARGET_UNAVAILABLE" in result and "LOS" not in result
    assert not conn.operations


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("remaining", ["1", "-1", "0", "'invalid'"])
def test_healing_does_not_confirm_damage_or_replace_an_attack_receipt(remaining):
    conn = AttackConn()
    conn.lua.execute(f"""
allowed.range=true
UnitManager.RequestOperation=function(_,op,params)
    record_operation(op,params)
    enemyHP=10;attacks={remaining}
end
""")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "damage dealt:" not in result
    assert ("OUTCOME_UNKNOWN" in result) == (remaining != "0"), result
    assert (state.pending_action_summary is None) == (remaining == "0")
    assert len(conn.operations) == 1


@pytest.mark.parametrize("moves,cost", [(2, 1), (1.5, 0.25), (0.75, 0.25)])
@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("remaining_attacks", [0, 1])
def test_native_civilian_entry_without_attack_consumption_confirms_once(moves, cost, remaining_attacks):
    conn = AttackConn()
    conn.lua.globals().moves = moves
    conn.lua.globals().cost = cost
    conn.lua.globals().attacks = remaining_attacks
    conn.lua.execute('''
unitInfo.RangedCombat=0;unitInfo.Range=0;enemyInfo.Combat=0
enemyInfo.UnitType='UNIT_MILITARY_ENGINEER'
UnitManager.RequestOperation=function(_,op,params)
    record_operation(op,params)
    x=params.x;y=params.y;moves=moves-cost
end
''')
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert "CIVILIAN_TILE_ENTERED" in result
    assert f"origin_x:20|origin_y:16|moves_before:{moves}" in result
    assert "Target fate unknown" in result
    assert len(conn.operations) == 1


def test_unavailable_bombard_preview_mapping_stays_unknown_without_changing_attack_mode():
    conn = AttackConn()
    conn.lua.execute('unitInfo.RangedCombat=0;unitInfo.Bombard=55;allowed.range=true;CombatTypes.BOMBARD=nil')
    result = asyncio.run(state_for(conn).attack_unit(8, 19, 16))
    assert 'RANGE_ATTACK|' in result and 'Combat estimate unknown' in result
    assert conn.operations == [('range', {'x': 19, 'y': 16})]
    assert conn.previews == []


@pytest.mark.parametrize('setup', [
    'distance=2',
    'genericAllowed=true',
    'unitInfo.RangedCombat=0;unitInfo.Bombard=55',
    "unitInfo.Domain='DOMAIN_AIR'",
    "unitInfo.Domain='DOMAIN_AIR';genericAllowed=true",
    'unitInfo.Combat=0;unitInfo.RangedCombat=0;unitInfo.Bombard=0',
    "unitInfo.Domain='DOMAIN_AIR';unitInfo.Combat=0;unitInfo.RangedCombat=0;unitInfo.Bombard=0;allowed.air=true",
    'GameInfo.Units[1]=nil',
    'GameInfo.Units=nil',
    'GameInfo=nil',
    'unitInfo.Domain=nil',
    'unitInfo.RangedCombat=nil;unitInfo.Bombard=nil',
    'unit.GetRangedCombat=function() return 0 end',
    'moves=0;allowed.range=true',
    'distance=3;allowed.range=true',
    'atPeace=true;allowed.range=true',
    'unitInfo.RangedCombat=0;allowed.move=false',
    'unitInfo.RangedCombat=0;movedIntoZOC=true',
])
def test_unavailable_or_unknown_attack_never_submits_any_operation_or_melee_preview(setup):
    conn = AttackConn()
    conn.lua.execute(setup)
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert result.startswith('Error:'), result
    assert conn.operations == []
    assert conn.previews == []
    assert state.pending_action_summary is None


@pytest.mark.parametrize("aa,visible,expected", [(75, True, 1), (0, True, 0), (75, False, 0)])
def test_passive_air_defense_is_a_visible_threat_without_an_offensive_attack(aa, visible, expected):
    conn = CandidateAttackConn()
    conn.lua.globals().visible = visible
    conn.lua.execute("""
enemyInfo.UnitType='UNIT_MOBILE_SAM';enemyInfo.Combat=0
enemy.GetCombat=function() return 0 end
enemy.GetRangedCombat=function() return 0 end
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function()return 'Other' end}
PlayersVisibility[0].IsUnitVisible=function() return visible end
""")
    conn.lua.globals().enemyInfo.AntiAirCombat = aa
    threats = asyncio.run(GameState(conn).get_threat_scan())
    assert [t.unit_type for t in threats] == ["UNIT_MOBILE_SAM"] * expected
    assert not conn.operations


class CandidateAttackConn(AttackConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
unit.GetName=function() return 'Warrior' end
unit.GetBuildCharges=function() return 0 end
unit.GetGreatPerson=function() return nil end
unit.GetMaxMoves=function() return 2 end
Map.GetPlotDistance=function(sx,sy,tx,ty)
    if tx==19 and ty==16 then return 1 end
    return 99
end
Map.GetUnitsAt=function(tx,ty)
    if tx~=19 or ty~=16 then return nil end
    return {Units=function()
        local seen=false
        return function() if not seen then seen=true;return enemy end end
    end}
end
''')


@pytest.mark.parametrize('setup', [
    'UnitManager.GetMoveToPathEx=nil',
    'UnitManager.GetMoveToPathEx=function() error("path unavailable") end',
    'UnitManager.GetMoveToPathEx=function() return nil end',
    'UnitManager.GetMoveToPathEx=function() return {} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={},turns={}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020},turns={1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={1,"1"}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={1,0/0}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={1,math.huge}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={2,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={0,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019},turns={2,2}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16021,16019},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16018},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={[1]=16020,[3]=16019},turns={[1]=1,[3]=1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019,extra=16018},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={16020,16019.5},turns={1,1}} end',
    'Map.GetPlotByIndex=function() return nil end',
    'UI.IsGameCoreBusy=function() return true end',
    'UI.IsGameCoreBusy=nil',
    'unit.HasMovedIntoZOC=nil',
    'unit.HasMovedIntoZOC=function() return nil end',
    'UnitManager.CanStartOperation=function() error("eligibility unavailable") end',
])
def test_unprovable_native_melee_path_is_neither_advertised_nor_submitted(setup):
    conn = CandidateAttackConn()
    conn.lua.execute('unitInfo.RangedCombat=0;' + setup)
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert result.startswith('Error: ATTACK_PATH_UNKNOWN|'), result
    assert conn.operations == [] and conn.previews == []
    assert state.pending_action_summary is None


def test_adjacent_ranged_target_still_requires_native_attack_eligibility():
    conn=CandidateAttackConn()
    conn.lua.execute('allowed.range=false')
    assert asyncio.run(state_for(conn).get_units())[0].targets==[]
    assert conn.operations==[]


@pytest.mark.parametrize('order', ['civilian,enemy', 'enemy,civilian'])
@pytest.mark.parametrize('melee,remaining_attacks,expected', [(False, 1, 1), (True, 0, 0)])
def test_unit_advice_shows_one_attackable_tile_for_a_visible_stack(order, melee, remaining_attacks, expected):
    conn = CandidateAttackConn()
    conn.lua.globals().attacks = remaining_attacks
    if melee:
        conn.lua.execute('unitInfo.RangedCombat=0')
    conn.lua.execute("""
local original = Map.GetUnitsAt
allowed.range=true
GameInfo.Units[3]={UnitType='UNIT_BUILDER'}
local civilian = setmetatable({GetType=function() return 3 end,GetDamage=function() return 0 end}, {__index=enemy})
Map.GetUnitsAt=function(x,y)
 if not original(x,y) then return nil end
 return {Units=function()
  local stack,i={civilian,enemy},0
  return function() i=i+1; return stack[i] end
 end}
end
""".replace('civilian,enemy', order))
    targets = asyncio.run(state_for(conn).get_units())[0].targets
    assert len(targets) == expected
    if expected:
        assert targets[0].count("@19,16") == 2


@pytest.mark.parametrize(('domain', 'distance', 'operation', 'permitted'), [
    ('DOMAIN_LAND', 1, 'range', False),
    ('DOMAIN_LAND', 2, 'range', True),
    ('DOMAIN_AIR', 1, 'air', False),
    ('DOMAIN_AIR', 4, 'air', True),
])
def test_bombard_and_air_targets_match_native_range_and_permission(domain, distance, operation, permitted):
    conn = CandidateAttackConn()
    native = conn.lua.globals()
    native.domain, native.target_distance = domain, distance
    native.operation, native.permitted = operation, permitted
    conn.lua.execute("""
unitInfo.Domain=domain
unitInfo.Combat=45
unitInfo.RangedCombat=0
unitInfo.Bombard=80
unitInfo.Range=target_distance
allowed[operation]=permitted
local unitsAt=Map.GetUnitsAt
Map.GetPlotDistance=function(sx,sy,tx,ty)
    if tx==x-target_distance and ty==y then return target_distance end
    return 99
end
Map.GetUnitsAt=function(tx,ty)
    if tx==x-target_distance and ty==y then return unitsAt(19,16) end
end
""")
    targets = asyncio.run(state_for(conn).get_units())[0].targets
    assert bool(targets) == permitted
    assert (operation, 'table') in conn.checks
    assert conn.operations == []


def test_visible_plot_does_not_reveal_an_undetected_defender_after_combat():
    conn = AttackConn()
    conn.lua.execute('PlayersVisibility[0].IsUnitVisible=function() return false end')
    conn.lua.execute(lua.build_attack_followup_query(19, 16))
    assert not any("UNIT_SWEDEN_CAROLEAN" in row for row in conn.rows)


@pytest.mark.parametrize('capability', [
    "unitInfo.UnitType='UNIT_SKIRMISHER';unitInfo.Range=1",
    "unitInfo.UnitType='UNIT_CATAPULT';unitInfo.RangedCombat=0;unitInfo.Bombard=35",
])
@pytest.mark.parametrize('answer', ['nil', '0', '"false"', '{}', 'error("unavailable")'])
def test_unknown_native_ranged_permission_never_advertises_simulates_or_submits(capability, answer):
    conn = CandidateAttackConn()
    conn.lua.execute(capability + ';UnitManager.CanStartOperation=function() return ' + answer + ' end')
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'ATTACK_ELIGIBILITY_UNKNOWN' in result, result
    assert result.outcome['status'] == 'not_submitted'
    assert conn.operations == [] and conn.previews == []
    assert state.pending_action_summary is None


@pytest.mark.parametrize('melee', [False, True])
@pytest.mark.parametrize('answer,expected', [
    ('0', 'NO_ATTACKS_REMAINING'), ('nil', 'ATTACK_AVAILABILITY_UNKNOWN'),
    ('"1"', 'ATTACK_AVAILABILITY_UNKNOWN'), ('-1', 'ATTACK_AVAILABILITY_UNKNOWN'),
    ('error("unavailable")', 'ATTACK_AVAILABILITY_UNKNOWN'),
])
def test_native_attack_budget_is_observed_before_advice_or_submission(answer, expected, melee):
    conn = CandidateAttackConn()
    if melee:
        conn.lua.execute('unitInfo.RangedCombat=0')
    conn.lua.execute('allowed.range=true;unit.GetAttacksRemaining=function() return ' + answer + ' end')
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert expected in result, result
    assert result.outcome['status'] == 'not_submitted'
    assert conn.operations == [] and conn.previews == []
    assert state.pending_action_summary is None


@pytest.mark.parametrize('answer', ['nil', '0', '"false"', '{}', 'error("unavailable")'])
def test_air_attack_also_requires_explicit_native_boolean_permission(answer):
    conn = CandidateAttackConn()
    conn.lua.execute('unitInfo.Domain="DOMAIN_AIR";UnitManager.CanStartOperation=function() return ' + answer + ' end')
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'ATTACK_ELIGIBILITY_UNKNOWN' in result, result
    assert result.outcome['status'] == 'not_submitted'
    assert conn.operations == [] and state.pending_action_summary is None


def test_air_advice_cannot_fall_back_to_ranged_operation_when_enum_is_missing():
    conn = CandidateAttackConn()
    conn.lua.execute('unitInfo.Domain="DOMAIN_AIR";UnitOperationTypes.AIR_ATTACK=nil;allowed.range=true')
    assert asyncio.run(state_for(conn).get_units())[0].targets == []
    assert conn.checks == [] and conn.operations == []


@pytest.mark.usefixtures('fast_action_confirmation')
def test_short_slot_replacement_cannot_supply_original_attack_consumption_evidence():
    conn = AttackConn()
    conn.lua.execute('''
unitInfo.RangedCombat=0
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);unit.GetID=function() return 1310728 end;attacks=0
end
''')
    state = state_for(conn)
    for _ in range(2):
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(8, 19, 16))
    assert len(conn.operations) == 1 and state.pending_action_summary is not None


@pytest.mark.parametrize('setup,expected', [
    ('unit.GetRange=nil', 'ATTACK_CAPABILITY_UNKNOWN'),
    ('unit.GetRange=function() return nil end', 'ATTACK_CAPABILITY_UNKNOWN'),
    ('unit.GetRange=function() error("unknown") end', 'ATTACK_CAPABILITY_UNKNOWN'),
    ('unit.GetRange=function() return 0/0 end', 'ATTACK_CAPABILITY_UNKNOWN'),
    ('unit.GetRange=function() return 1 end', 'OUT_OF_RANGE'),
])
def test_static_range_cannot_replace_or_override_current_native_range(setup, expected):
    conn = CandidateAttackConn()
    conn.lua.execute('allowed.range=true;Map.GetPlotDistance=function() return 2 end;' + setup)
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].targets == []
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert expected in result, result
    assert conn.operations == [] and conn.previews == [] and state.pending_action_summary is None
