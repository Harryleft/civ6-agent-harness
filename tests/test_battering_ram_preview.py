"""Read-only siege evidence for the attacker, not an activation on the ram."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_unit_attack_city import SiegeConn, city_roster_conn, state_for


def siege():
    conn = SiegeConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_SWORDSMAN';unitInfo.PromotionClass='PROMOTION_CLASS_MELEE'
unitInfo.RangedCombat=0;unitInfo.Range=0
GameInfo.Units[3]={UnitType='UNIT_BATTERING_RAM'}
GameInfo.UnitAbilities={[4]={UnitAbilityType='ABILITY_ENABLE_WALL_ATTACK_PROMOTION_CLASS'}}
abilities={4}
ram={GetAbility=function()return {GetAbilities=function()return abilities end}end,
 GetOwner=function()return 0 end,GetID=function()return 131073 end,
 GetX=function()return 18 end,GetY=function()return 16 end,GetType=function()return 3 end}
roster={unit,ram}
Players[0].GetUnits=function()return {Members=function()return ipairs(roster)end}end
Map.GetPlotDistance=function(ax,ay,bx,by)return math.abs(ax-bx) end
GameInfo.Buildings={BUILDING_WALLS={Index=10,OuterDefenseHitPoints=100},
 BUILDING_CASTLE={Index=11},BUILDING_STAR_FORT={Index=12}}
built={[10]=true,[11]=false,[12]=false}
city.GetBuildings=function()return {HasBuilding=function(_,i)return built[i] end}end
CombatResultParameters.DEFENSE_DAMAGE_TO='outer'
outer=27
CombatManager.SimulateAttackInto=function(actor)
 if change then change() end
 return {attacker={id=actor,strength=41,modifier=0,damage=17},
  defender={id=center:GetComponentID(),strength=40,modifier=0,damage=3,outer=outer}}
end
""")
    return conn


def preview(conn):
    result = json.loads(asyncio.run(GameState(conn).get_combat_preview(1245192, 19, 16)))
    assert conn.operations == []
    return result


def test_adjacent_ram_is_a_candidate_without_escort_and_native_wall_damage_is_separate():
    result = preview(siege())
    assert result['status'] == 'estimated', result
    assert result['damage_to_target'] == 3
    assert result['damage_to_walls'] == 27
    assert result['target']['wall_hp'] == 100
    assert result['target']['wall_building'] == 'BUILDING_WALLS'
    assert result['battering_ram']['adjacent_unit_ids'] == [131073]
    assert result['battering_ram']['eligibility'] == 'candidate'


@pytest.mark.parametrize('setup,expected', [
    ("unitInfo.PromotionClass='PROMOTION_CLASS_ANTI_CAVALRY'", 'candidate'),
    ("unitInfo.PromotionClass='PROMOTION_CLASS_HEAVY_CAVALRY'", 'ineligible'),
    ("unitInfo.PromotionClass=nil", 'unknown'),
    ("built[11]=true", 'ineligible'),
    ("built[11]=true;built[12]=true", 'ineligible'),
    ("wallHP=0", 'ineligible'),
    ("built[11]=nil", 'unknown'),
    ("city.GetBuildings=nil", 'unknown'),
    ("GameInfo.UnitAbilities[4].UnitAbilityType='ABILITY_ENABLE_WALL_ATTACK'", 'unknown'),
    ("abilities={}", 'unknown'),
    ("ram.GetAbility=nil", 'unknown'),
    ("ram.GetX=function()return 17 end", 'ineligible'),
    ("roster={unit}", 'ineligible'),
    ("ram.GetOwner=function()return 1 end", 'unknown'),
    ("center.GetMaxDamage=function()return 200 end", 'unknown'),
])
def test_promotion_class_and_defenses_bound_xp2_support_without_guessing_urban_defenses(setup, expected):
    conn = siege()
    conn.lua.execute(setup)
    result = preview(conn)
    assert result['status'] == 'estimated'
    assert result['battering_ram']['eligibility'] == expected
    assert result['damage_to_walls'] == 27  # Eligibility never replaces the engine estimate.


@pytest.mark.parametrize('value,expected', [('0', 0), ('nil', None), ('-1', None), ('0/0', None)])
def test_native_outer_damage_distinguishes_zero_and_unknown(value, expected):
    conn = siege()
    conn.lua.execute('outer=' + value)
    result = preview(conn)
    assert result['damage_to_target'] == 3
    assert result['damage_to_walls'] == expected


@pytest.mark.parametrize('change', ['wallHP=90', 'built[11]=true', 'roster={unit}'])
def test_changed_siege_facts_do_not_survive_simulation(change):
    conn = siege()
    conn.lua.execute('change=function() ' + change + ' end')
    result = preview(conn)
    assert result['status'] == 'unknown' and 'damage_to_walls' not in result


def test_hidden_city_is_not_inspected_for_ram_support():
    conn = siege()
    conn.lua.execute('''
PlayersVisibility[0].IsVisible=function()return false end
city.GetBuildings=function()hiddenRead=true end
''')
    result = preview(conn)
    assert result['status'] == 'unknown' and 'battering_ram' not in result
    assert conn.lua.eval('hiddenRead') is None


def test_support_is_rechecked_after_upgrade_and_attack_observes_actual_wall_change():
    from test_attack_mode_lua import state_for

    conn = siege()
    state = state_for(conn)
    result = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert result['battering_ram']['units_with_wall_attack_ability'] == [131073]
    assert result['damage_to_walls'] == 27 and not conn.operations
    attack = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'UNIT_CITY_ATTACK_CONFIRMED' in attack and 'wall:100->70' in attack
    assert len(conn.operations) == 1
    conn.lua.execute("""
Game.GetCurrentGameTurn=function()return 114 end
moves=2;attacks=1
GameInfo.Units[4]={UnitType='UNIT_SIEGE_TOWER'}
ram.GetType=function()return 4 end
""")
    later = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))
    assert later['scope']['turn'] == 114
    assert later['target']['wall_hp'] == 70
    assert later['battering_ram']['adjacent_unit_ids'] == []
    assert later['battering_ram']['eligibility'] == 'ineligible' and len(conn.operations) == 1


def ironclad():
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_IRONCLAD';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Range=0;unitInfo.Bombard=0;unitInfo.Combat=70
unit.GetName=function()return 'Ironclad' end
turn=113
Game.GetCurrentGameTurn=function()return turn end
CombatManager.SimulateAttackInto=function(actor,mode,tx,ty)
 assert(mode==nil and tx==19 and ty==16)
 if changeWall then wallHP=0 end
 return {attacker={id=actor,strength=70,modifier=0,damage=12},
  defender={id=center:GetComponentID(),strength=60,modifier=0,damage=30}}
end
""")
    return conn


def test_melee_estimate_is_stale_if_only_the_city_wall_changes_during_simulation():
    conn = ironclad()
    conn.lua.execute("changeWall=true")
    result = json.loads(asyncio.run(state_for(conn).get_combat_preview(1245192, 19, 16)))
    assert result["status"] == "unknown", result
    assert conn.operations == []


def test_ironclad_wall_damage_and_next_turn_zero_defense_capture():
    conn = ironclad()
    game = state_for(conn)
    unit, = asyncio.run(game.get_units())
    assert (unit.unit_type, unit.unit_id, unit.unit_index) == ("UNIT_IRONCLAD", 1245192, 8)
    assert "wall:100,garrison:200" in unit.targets[0]
    result = asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert "wall:100->70" in result and "owner:2->2" in result
    assert not asyncio.run(game.get_units())[0].targets
    conn.lua.execute("""
turn=114;moves=2;attacks=1;wallHP=0;cityHP=0
UnitManager.RequestOperation=function(_,op,p)
 record_operation(op,p);moves=0;attacks=0;x=p.x;y=p.y
 cityOwner=0;cityID=262144;cityHP=200
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=2,componentID=7}})
end
""")
    assert "wall:0,garrison:0" in asyncio.run(game.get_units())[0].targets[0]
    preview = json.loads(asyncio.run(game.get_combat_preview(unit.unit_id, 19, 16)))
    assert preview["status"] == "estimated" and preview["mode"] == "MELEE"
    assert preview["target"]["kind"] == "city" and preview["target"]["hp"] == 0
    assert len(conn.operations) == 1
    result = asyncio.run(game.attack_unit(unit.unit_id, 19, 16))
    assert "owner:2->0" in result and "target:2:65536" in result
    assert conn.operations == [(1, {"x": 19, "y": 16, "modifiers": 7})] * 2


def wall_attack(event="emit(2,7,1,30,0)", setup=""):
    conn = siege()
    conn.lua.execute("""
local observe
Events.DistrictDamageChanged={
 Add=function(h) observe=h end,
 Remove=function(h) if h==observe then observe=nil end end}
function emit(...) if observe then observe(...) end end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 """ + event + """
 request(...)
end
""" + setup)
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "UNIT_CITY_ATTACK_CONFIRMED" in result and "wall:100->70" in result
    assert len(conn.operations) == 1
    return result


def test_confirmed_attack_separates_ram_source_from_estimate_and_observed_outer_event():
    result = wall_attack()
    assert "ram_candidates_at_submit:131073" in result
    assert "wall_damage_estimate:27" in result
    assert "wall_damage_event:30" in result
    assert "ram_bonus:unknown" in result and "ram_contribution:unknown" in result


@pytest.mark.parametrize('event', [
    '', 'emit(1,7,1,30,0)', 'emit(2,8,1,30,0)', 'emit(2,7,0,30,0)',
    'emit(2,7,1,31,1)', 'emit(2,7,1,29,0)', 'emit(2,7,1,30,0);emit(2,7,1,30,0)',
])
def test_unmatched_outer_event_keeps_known_hp_change_but_no_damage_attribution(event):
    result = wall_attack(event)
    assert 'wall_damage_event:unknown' in result
    assert 'ram_contribution:unknown' in result


@pytest.mark.parametrize('setup', [
    'built[11]=true', 'ram.GetAbility=nil', "unitInfo.PromotionClass='PROMOTION_CLASS_HEAVY_CAVALRY'",
    'roster={unit}', 'change=function()roster={unit}end',
])
def test_non_candidate_does_not_get_credit_for_matching_wall_damage(setup):
    assert 'ram_candidates_at_submit' not in wall_attack(setup=setup)


def test_attack_uses_final_native_estimate_and_never_picks_one_of_two_rams():
    result = wall_attack(setup="""
local other=setmetatable({GetID=function()return 65539 end},{__index=ram})
roster={unit,ram,other}
change=function()outer=outer+1 end
""")
    assert 'ram_candidates_at_submit:65539,131073' in result
    assert 'wall_damage_estimate:30|' in result and 'wall_damage_event:30|' in result
    assert 'ram_bonus:unknown|ram_contribution:unknown' in result


def test_optional_wall_observer_cannot_block_attack_or_invent_zero_damage():
    result = wall_attack(setup="Events.DistrictDamageChanged=nil;outer=nil")
    assert 'wall_damage_estimate:unknown|wall_damage_event:unknown' in result


@pytest.mark.usefixtures('fast_action_confirmation')
def test_wall_event_alone_does_not_confirm_attack_and_late_confirmation_uses_original_ram():
    conn = siege()
    conn.lua.execute("""
Events.DistrictDamageChanged={Add=function(f)observe=f end,Remove=function()observe=nil end}
local fire=Events.CombatVisEnd.Fire
Events.CombatVisEnd.Fire=function(data)
 observe(2,7,1,30,0)
 finish=function()fire(data)end
end
""")
    game = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(game.attack_unit(1245192, 19, 16))
    conn.lua.execute('roster={unit};finish()')
    result = asyncio.run(game.attack_unit(1245192, 19, 16))
    assert 'ram_candidates_at_submit:131073' in result and 'wall_damage_event:30' in result
    assert len(conn.operations) == 1 and conn.lua.eval('observe') is None
