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
ram={IsDead=function()return false end,IsDelayedDeath=function()return false end,
 GetAbility=function()return {GetAbilities=function()return abilities end}end,
 GetOwner=function()return 0 end,GetID=function()return 131073 end,
 GetX=function()return 18 end,GetY=function()return 16 end,GetType=function()return 3 end}
roster={unit,ram}
Players[0].GetUnits=function()return {Members=function()return ipairs(roster)end,GetCount=function()return #roster end}end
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
    before = conn.lua.eval("wallHP")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert "UNIT_CITY_ATTACK_CONFIRMED" in result and f"wall:{before}->{before-30}" in result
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


def test_no_ram_control_retains_native_estimate_and_outer_event_without_a_bonus_claim():
    result = wall_attack(setup="ram.GetX=function()return 17 end;outer=6;PlayerManager={GetAliveMinors=function()return {}end}")
    assert 'adjacent_rams_at_submit:none' in result
    assert 'adjacent_siege_towers_at_submit:none' in result
    assert 'akkad_suzerain_at_submit:false' in result
    assert 'wall_damage_estimate:6|wall_damage_event:30' in result
    assert 'ram_candidates_at_submit' not in result and 'ram_bonus' not in result


MIXED_SUPPORT = """
GameInfo.Units[4]={UnitType='UNIT_SIEGE_TOWER'}
local tower=setmetatable({GetID=function()return 65540 end,GetType=function()return 4 end},{__index=ram})
local other=setmetatable({GetID=function()return 65539 end,GetAbility=function()return nil end},{__index=ram})
roster={unit,ram,other,tower}
PlayerManager={GetAliveMinors=function()return {Players[7]}end}
local diplo=Players[0]:GetDiplomacy()
Players[0].GetDiplomacy=function()return diplo end
diplo.HasMet=function()return true end
Players[7]={GetID=function()return 7 end,GetInfluence=function()return {GetSuzerain=function()return 0 end}end}
PlayerConfigurations[7]={GetLeaderTypeName=function()return 'LEADER_MINOR_CIV_AKKAD' end}
"""


def test_preview_and_receipt_keep_other_possible_sources_separate_from_qualified_rams():
    conn = siege()
    conn.lua.execute(MIXED_SUPPORT)
    support = preview(conn)['battering_ram']
    assert support['adjacent_unit_ids'] == [65539, 131073]
    assert support['units_with_wall_attack_ability'] == [131073]
    assert support['adjacent_siege_tower_ids'] == [65540]
    assert support['akkad_suzerain'] is True
    result = wall_attack(setup=MIXED_SUPPORT)
    assert 'adjacent_rams_at_submit:65539,131073' in result
    assert 'adjacent_siege_towers_at_submit:65540' in result
    assert 'akkad_suzerain_at_submit:true' in result
    assert 'ram_candidates_at_submit:131073|' in result
    assert 'ram_bonus:unknown|ram_contribution:unknown' in result


def test_unmet_minor_identity_stays_hidden_and_incomplete_roster_is_not_a_no_ram_control():
    conn = siege()
    setup = MIXED_SUPPORT + """
diplo.HasMet=function()return false end
PlayerConfigurations[7].GetLeaderTypeName=function()leaked=true end
roster={}
"""
    conn.lua.execute(setup)
    support = preview(conn)['battering_ram']
    assert support['adjacent_unit_ids'] is None and support['adjacent_siege_tower_ids'] is None
    assert support['akkad_suzerain'] is None and conn.lua.eval('leaked') is None
    assert 'adjacent_rams_at_submit:none' not in wall_attack(setup=setup)


@pytest.mark.parametrize('change', ['table.remove(roster)', 'diplo.HasMet=function()return false end'])
def test_changed_competing_support_invalidates_preview_and_final_source_snapshot(change):
    conn = siege()
    conn.lua.execute(MIXED_SUPPORT + 'change=function() ' + change + ' end')
    assert preview(conn)['status'] == 'unknown'
    setup = MIXED_SUPPORT + 'local n=0;change=function() n=n+1;if n==3 then ' + change + ' end end'
    result = wall_attack(setup=setup)
    assert 'ram_candidates_at_submit' not in result
    assert 'ram_context_at_submit:unknown' in result
    assert 'wall_damage_event:30' in result and 'wall_damage_estimate:27' not in result


def test_missing_member_cannot_be_mistaken_for_an_empty_support_list():
    setup = """
roster={unit}
Players[0].GetUnits=function()return {Members=function()return ipairs(roster)end,GetCount=function()return 2 end}end
"""
    conn = siege()
    conn.lua.execute(setup)
    assert preview(conn)['battering_ram']['adjacent_unit_ids'] is None
    result = wall_attack(setup=setup)
    assert 'adjacent_rams_at_submit:unknown' in result
    assert 'wall_damage_event:30' in result


COMBAT_WALL = """
wallHP=75
CombatResultParameters.FINAL_DEFENSE_DAMAGE_TO='final'
CombatResultParameters.MAX_DEFENSE_HIT_POINTS='cap'
Events.Combat={Add=function(h)combat=h end,Remove=function(h)if h==combat then combat=nil end end}
function hit(edit)
 local attacker={id=unit:GetComponentID()}
 local defender={id=center:GetComponentID(),outer=30,final=55,cap=100}
 if edit then edit(attacker,defender) end
 if combat then combat({attacker=attacker,defender=defender}) end
end
"""


@pytest.mark.parametrize("support", ["", "roster={unit}"])
def test_combat_wall_damage_is_the_increment_on_an_already_damaged_wall(support):
    result = wall_attack("hit();emit(2,7,1,55,25)", COMBAT_WALL + support)
    assert 'wall_damage_estimate:27|wall_damage_event:30|combat_wall_damage:30' in result
    assert 'wall:75->45' in result
    assert ('ram_contribution:unknown' in result) == (not support)


@pytest.mark.parametrize('event', [
    'hit(function(a,d)a.id.id=8 end)', 'hit(function(a,d)d.id.player=1 end)',
    'hit(function(a,d)d.outer=29 end)', 'hit(function(a,d)d.final=30 end)',
    'hit(function(a,d)d.cap=105 end)', 'hit();hit()',
])
def test_mismatched_combat_event_does_not_replace_district_or_hp_evidence(event):
    result = wall_attack(event + ";emit(2,7,1,55,25)", COMBAT_WALL)
    assert 'wall_damage_event:30|combat_wall_damage:unknown' in result
    assert 'ram_bonus:unknown|ram_contribution:unknown' in result


def test_combat_wall_damage_survives_missing_district_callback():
    result = wall_attack("hit()", COMBAT_WALL + 'Events.DistrictDamageChanged=nil')
    assert 'wall_damage_event:unknown|combat_wall_damage:30' in result


def test_combat_can_confirm_zero_outer_damage_when_only_the_garrison_is_hit():
    conn = siege()
    conn.lua.execute(COMBAT_WALL + """
outer=0
local attack=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 hit(function(a,d)d.outer=0;d.final=25 end)
 attack(...)
 wallHP=75;cityHP=cityHP-17
end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert 'wall:75->75|garrison:200->183' in result
    assert 'wall_damage_estimate:0|wall_damage_event:unknown|combat_wall_damage:0' in result
    assert 'ram_contribution:unknown' in result
    assert len(conn.operations) == 1 and conn.lua.eval('combat') is None


@pytest.mark.parametrize('suzerain,expected', [('-1', False), ('2', False), ('nil', None)])
def test_unmet_minor_does_not_hide_known_local_suzerainty_or_expose_a_foreign_identity(suzerain, expected):
    setup = MIXED_SUPPORT + """
diplo.HasMet=function()return false end
PlayerConfigurations[7].GetLeaderTypeName=function()leaked=true end
Players[7].GetInfluence=function()return {GetSuzerain=function()return """ + suzerain + """ end}end
"""
    conn = siege()
    conn.lua.execute(setup)
    assert preview(conn)['battering_ram']['akkad_suzerain'] is expected
    assert conn.lua.eval('leaked') is None
    expected_text = "unknown" if expected is None else "false"
    assert f"akkad_suzerain_at_submit:{expected_text}|" in wall_attack(setup=setup)


def test_same_city_out_in_out_replay_separates_the_pair_difference_from_one_event():
    def run(near, estimate, actual):
        conn = siege()
        conn.lua.globals().near = near
        conn.lua.globals().outer = estimate
        conn.lua.globals().wallHit = actual
        conn.lua.execute("""
unitInfo.UnitType='UNIT_WARRIOR'
local simulate=CombatManager.SimulateAttackInto
CombatManager.SimulateAttackInto=function(...)
 local preview=simulate(...)
 preview.attacker.damage=35;preview.defender.damage=1
 return preview
end
ram.GetX=function()return near and 18 or 17 end
PlayerManager={GetAliveMinors=function()return {} end}
CombatResultParameters.DAMAGE_FROM='dealt'
CombatResultParameters.FINAL_DEFENSE_DAMAGE_TO='final'
CombatResultParameters.MAX_DEFENSE_HIT_POINTS='cap'
Events.Combat={Add=function(h)combat=h end,Remove=function()combat=nil end}
Events.DistrictDamageChanged={Add=function(h)district=h end,Remove=function()district=nil end}
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 combat({attacker={id=unit:GetComponentID(),dealt=0,damage=36},
  defender={id=center:GetComponentID(),dealt=36,damage=1,outer=wallHit,final=wallHit,cap=100}})
 district(2,7,1,wallHit,0);district(2,7,0,1,0)
 request(...)
 wallHP=100-wallHit;cityHP=199;unit.GetDamage=function()return 36 end
end
""")
        result = preview(conn)
        assert result['battering_ram']['adjacent_unit_ids'] == ([131073] if near else [])
        assert result['battering_ram']['adjacent_siege_tower_ids'] == []
        receipt = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
        assert len(conn.operations) == 1
        fields = dict(item.split(':', 1) for item in receipt.splitlines()[-1].split('|')[1:])
        assert fields['garrison'] == '200->199' and fields['attacker_hp'] == '100->64'
        assert fields.get('ram_candidates_at_submit') == ('131073' if near else None)
        if near:
            assert fields['ram_bonus'] == fields['ram_contribution'] == 'unknown'
        observed = 100 - int(fields['wall'].split('->')[1])
        assert int(fields['combat_wall_damage']) == int(fields['wall_damage_event']) == observed
        assert int(fields['wall_damage_estimate']) == result['damage_to_walls']
        return result['damage_to_walls'], observed

    outside = run(False, 3, 4)
    inside = run(True, 26, 27)
    assert run(False, 3, 4) == outside
    assert inside[0] - outside[0] == inside[1] - outside[1] == 23


@pytest.mark.parametrize("setup,candidates,context", [
    ("PlayerManager={GetAliveMinors=function()return {}end}", [131073], "single_candidate"),
    ("", [131073], "unknown"),
    ("ram.IsDelayedDeath=function()return true end", None, "unknown"),
    ("built[11]=true", [], "ineligible"),
    (MIXED_SUPPORT + "roster[3].GetAbility=ram.GetAbility", [65539, 131073], "multiple_candidates"),
    (MIXED_SUPPORT + "PlayerManager.GetAliveMinors=function()return {}end", [131073], "competing_support"),
    (MIXED_SUPPORT + "table.remove(roster);PlayerManager.GetAliveMinors=function()return {}end", [131073], "unknown"),
])
def test_preview_and_confirmation_distinguish_verified_candidates_from_other_sources(setup, candidates, context):
    conn = siege()
    conn.lua.execute(setup)
    support = preview(conn)["battering_ram"]
    assert support["candidate_unit_ids"] == candidates
    assert support["candidate_context"] == context
    result = wall_attack(setup=setup)
    assert f"ram_context_at_submit:{context}|" in result
    if candidates:
        assert "ram_bonus:unknown|ram_contribution:unknown" in result


@pytest.mark.parametrize("disabled,expected", [
    ("true", "single_candidate"), ("false", "competing_support"), ("nil", "unknown")
])
def test_akkad_bonus_can_be_disabled_independently_of_suzerainty(disabled, expected):
    setup = MIXED_SUPPORT + """
roster={unit,ram}
Players[7].GetInfluence=function()return {GetSuzerain=function()return 0 end,
 IsSuzerainUniqueBonusDisabled=function()return """ + disabled + """ end}end
"""
    conn = siege()
    conn.lua.execute(setup)
    support = preview(conn)["battering_ram"]
    assert support["akkad_suzerain"] is True
    assert support["akkad_unique_bonus_disabled"] is {"true": True, "false": False, "nil": None}[disabled]
    assert support["candidate_context"] == expected
    result = wall_attack(setup=setup)
    assert f"akkad_unique_bonus_disabled_at_submit:{disabled if disabled != 'nil' else 'unknown'}|" in result
    assert f"ram_context_at_submit:{expected}|" in result


def ram_status(change=""):
    from test_unit_promotion_candidates import PromotionReadConn

    class RamStatusConn(PromotionReadConn):
        async def execute_in_named_state(self, context, source):
            self.lua.globals().core = context == "GameCore_Tuner"
            if context == "GameCore_Tuner":
                self.lua.execute(change)
                self.rows.clear()
                self.lua.execute(source)
                return list(self.rows)
            return await super().execute_in_named_state(context, source)

    conn = RamStatusConn("""
GameInfo.Units[7].UnitType='UNIT_BATTERING_RAM'
GameInfo.UnitAbilities={[4]={Hash=-111,UnitAbilityType='ABILITY_ENABLE_WALL_ATTACK_PROMOTION_CLASS'}}
unit.GetType=unit.GetUnitType
unit.GetAbility=function()return {GetAbilities=function()return core and {{Ability=4,Count=1}} or {4} end}end
Players={[0]={GetUnits=function()return {Members=function()return ipairs({unit})end}end}}
GameEffects={
 GetModifiers=function()assert(core);return {17,18,19} end,
 GetModifierDefinition=function(i)return {Id=i==18 and "ENABLE_WALL_ATTACK_ANTI_CAVALRY" or "ENABLE_WALL_ATTACK_MELEE"}end,
 GetModifierOwner=function(i)return i==19 and 11 or 10 end,
 GetModifierActive=function(i)return i~=18 end,
 GetObjectsPlayerId=function(o)return o==11 and 1 or 0 end,
 GetObjectType=function()return "LOC_MODIFIER_OBJECT_UNIT" end,
 GetObjectString=function(o)assert(o==10);return "Unit: 1441796, Owner: 0, SubType: 1, SubValue: -111, Type: 7 Position: 40x26" end,
 GetModifierSubjectCount=function(i)return i==17 and 1 or 0 end,
 GetModifierSubjects=function(i)if i==17 then return {10} end end}
""")
    result = asyncio.run(GameState(conn).get_unit_status(1441796))
    assert conn.lua.eval("writes") == 0
    return result


def test_ram_status_reports_own_active_and_inactive_wall_attack_instances_without_damage_claims():
    data = ram_status()["data"]
    assert data["wall_attack_modifiers"] == [
        {"modifier_id": "ENABLE_WALL_ATTACK_ANTI_CAVALRY", "instance_id": 18, "active": False, "owner_is_subject": False},
        {"modifier_id": "ENABLE_WALL_ATTACK_MELEE", "instance_id": 17, "active": True, "owner_is_subject": True},
    ]


@pytest.mark.parametrize("change", [
    "turn=73", "x=41", "GameEffects=nil", "GameInfo.UnitAbilities[4].Hash=2",
    "GameEffects.GetModifiers=function()return {}end",
    "GameEffects.GetModifierActive=function()return nil end",
])
def test_unknown_native_modifiers_do_not_erase_verified_ram_identity_or_mean_inactive(change):
    report = ram_status(change)
    assert report["data"]["unit_id"] == 1441796
    assert report["data"]["wall_attack_modifiers"] is None
    assert "wall_attack_modifiers" in report["unknown_fields"]


def test_lost_modifier_subjects_preserve_the_verified_instance_and_active_flag():
    report = ram_status("GameEffects.GetModifierSubjects=function()return {}end")
    modifier = report["data"]["wall_attack_modifiers"][1]
    assert modifier["instance_id"] == 17 and modifier["active"] is True
    assert modifier["owner_is_subject"] is None
    assert "wall_attack_modifiers" in report["unknown_fields"]
