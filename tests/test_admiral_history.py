import asyncio

import pytest

from civ_api import GameState
from test_public_reports import engine


class History:
    def __init__(self):
        self.lua, self.rows = engine("""
turn=104
Game.GetCurrentGameTurn=function()return turn end
Game.GetGreatPeople=function()return {GetPastTimeline=function() return {
 {Individual=3,Claimant=0,Turn=104},{Individual=5,Claimant=1,Turn=103}
} end}end
function rows(data)
 return function() local i=0;return function()i=i+1;return data[i] end end
end
local person="GREAT_PERSON_INDIVIDUAL_LEIF_ERIKSON"
local class="GREAT_PERSON_CLASS_ADMIRAL"
sight="GREATPERSON_LEIF_ERIKSON_SIGHT_BONUS"
local ability="ABILITY_ERIKSON_NAVAL_SIGHT"
GameInfo.GreatPersonIndividuals={
 [3]={Index=3,GreatPersonIndividualType=person,GreatPersonClassType=class,Name="Leif"},
 [5]={Index=5,GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_ZHENG_HE",GreatPersonClassType=class,Name="Zheng"}}
setmetatable(GameInfo.GreatPersonIndividuals,{__call=function(t)return rows({t[3],t[5]})() end})
link={GreatPersonIndividualType=person,ModifierId=sight,AttachmentTargetType="GREAT_PERSON_ACTION_ATTACHMENT_TARGET_PLAYER"}
GameInfo.GreatPersonIndividualActionModifiers=rows({link,
 {GreatPersonIndividualType=person,ModifierId="INSTANT",AttachmentTargetType=link.AttachmentTargetType}})
grant={ModifierId=sight,ModifierType="MODIFIER_PLAYER_UNITS_GRANT_ABILITY",Permanent=true}
GameInfo.Modifiers=rows({grant,
 {ModifierId="ERIKSON_NAVAL_UNITS_SIGHT_RANGE",ModifierType="MODIFIER_PLAYER_UNIT_ADJUST_SIGHT"},
 {ModifierId="LASKARINA_BOUBOULINA_BONUS_EXPERIENCE",ModifierType="MODIFIER_PLAYER_UNIT_ADJUST_UNIT_EXPERIENCE_MODIFIER"},
 {ModifierId="INSTANT",ModifierType="MODIFIER_PLAYER_GRANT_YIELD",Permanent=true},
 {ModifierId="PASSIVE",ModifierType=grant.ModifierType,Permanent=true}})
GameInfo.ModifierArguments=rows({{ModifierId=sight,Name="AbilityType",Value=ability}})
GameInfo.UnitAbilityModifiers=rows({
 {UnitAbilityType=ability,ModifierId="ERIKSON_NAVAL_UNITS_SIGHT_RANGE"},
 {UnitAbilityType="ABILITY_GREAT_ADMIRAL_MOVEMENT",ModifierId="GREAT_GENERAL_MOVEMENT"},
 {UnitAbilityType="ABILITY_LASKARINA_BOUBOULINA_BONUS_EXPERIENCE",ModifierId="LASKARINA_BOUBOULINA_BONUS_EXPERIENCE"}})
GameInfo.GreatPersonIndividualBirthModifiers=rows({})
GameInfo.UnitPromotions={[9]={Index=9,UnitPromotionType="PROMOTION_EMBOLON"}}
GameInfo.Units={[1]={UnitType="UNIT_GALLEY",Domain="DOMAIN_SEA",FormationClass="FORMATION_CLASS_NAVAL"},
 [2]={UnitType="UNIT_WARRIOR",Domain="DOMAIN_LAND",FormationClass="FORMATION_CLASS_LAND_COMBAT"}}
GameInfo.UnitAbilities={[7]={UnitAbilityType="ABILITY_GREAT_ADMIRAL_MOVEMENT"},[4]={UnitAbilityType=ability},[6]={UnitAbilityType="ABILITY_GREAT_ADMIRAL_STRENGTH"}}
function ship(id,kind)
 return {id=id,abilities={6,4},GetOwner=function()return 0 end,GetID=function(self)return self.id end,
 moves=2,max=3,xp=7,promotions={},x=24,y=9,GetX=function(self)return self.x end,GetY=function(self)return self.y end,
 GetMovesRemaining=function(self)return self.moves end,GetMaxMoves=function(self)return self.max end,
 GetExperience=function(self)return {GetExperiencePoints=function()return self.xp end,GetPromotions=function()return self.promotions end}end,
 GetType=function()return kind end,GetAbility=function(self)return {GetAbilities=function()
 if not core then return self.abilities end
 local list={}
 for _,a in ipairs(self.abilities) do list[#list+1]={Ability=a,Count=1} end
 return list end} end}
end
roster={ship(65537,1),ship(65538,2)}
Players[0].GetUnits=function()return {Members=function()return ipairs(roster)end} end
active=true;instances={17,18,19}
GameEffects={GetModifiers=function()return instances end,
 GetModifierDefinition=function(id)return {Id=id==19 and "PASSIVE" or sight}end,
 GetModifierOwner=function(id)return id+100 end,
 GetObjectsPlayerId=function(obj)return obj==118 and 1 or 0 end,
 GetModifierActive=function(id)return active end,
 GetModifierSubjectCount=function(id)return active and 1 or 0 end,
 GetModifierSubjects=function(id)if active then return {203} end end,
 GetObjectString=function(obj)return "Unit: "..roster[1].id..", Owner: 0, SubType: 0, SubValue: 0, Type: 1 Position: 24x9" end,
 GetObjectType=function(obj)return obj==117 and "LOC_MODIFIER_OBJECT_PLAYER" or "LOC_MODIFIER_OBJECT_UNIT" end}
""")
        self.states = []
        self.before_core = ""

    async def execute_in_named_state(self, state, code):
        self.states.append(state)
        self.lua.globals().core = state == 'GameCore_Tuner'
        if state == 'GameCore_Tuner':
            self.lua.execute(self.before_core)
        self.rows.clear()
        self.lua.execute(code)
        return list(self.rows)

    async def execute_write(self, code):
        return await self.execute_in_named_state("InGame", code)


def history(game, **kwargs):
    return asyncio.run(game.get_public_report("great-people-history", **kwargs))


def effect(report):
    person, foreign = report['data']['people']
    assert 'admiral_effects' not in foreign
    entry, = person['admiral_effects']
    return entry


@pytest.mark.parametrize("probe", ["identity", "empty_page"])
def test_rewind_before_recruitment_invalidates_future_effects_even_when_no_admiral_is_queried(probe):
    conn = History()
    game = GameState(conn)
    first = effect(history(game))
    assert first["naval_unit_ids"] == [65537]
    conn.lua.execute("turn=103")
    if probe == "identity":
        assert asyncio.run(game.get_game_identity()) == ("sumeria", 7)
    else:
        conn.lua.execute("original=Game.GetGreatPeople;Game.GetGreatPeople=function() return {GetPastTimeline=function()return {} end} end")
        assert not history(game)["data"]["people"]
        conn.lua.execute("Game.GetGreatPeople=original")
    conn.lua.execute("turn=105")
    assert "previous" not in effect(history(game))


def test_public_history_reobserves_player_modifier_and_actual_naval_ability_across_turns():
    conn = History()
    game = GameState(conn)
    first = effect(history(game))
    assert first['modifier_id'] == 'GREATPERSON_LEIF_ERIKSON_SIGHT_BONUS'
    assert first['ability'] == 'ABILITY_ERIKSON_NAVAL_SIGHT'
    assert first['instances'] == [{'id': 17, 'active': True, 'subject_count': 1,
                                   'owner_type': 'LOC_MODIFIER_OBJECT_PLAYER',
                                   'local_subjects': [{'object_id': 203, 'type': 'LOC_MODIFIER_OBJECT_UNIT', 'unit': {'unit_id': 65537, 'unit_type': 'UNIT_GALLEY', 'x': 24, 'y': 9}}]}]
    assert first['naval_unit_ids'] == [65537]
    assert conn.states == ['InGame', 'GameCore_Tuner']
    conn.lua.execute('turn=105;roster[3]=ship(131075,1)')
    later = effect(history(game))
    assert later['previous']['turn'] == 104
    assert later['previous']['instances'] == first['instances']
    assert later['previous']['naval_unit_ids'] == [65537]
    assert later['naval_unit_ids'] == [65537, 131075]
    conn.lua.execute('turn=106;active=false;roster[1].abilities={};roster[3]=nil')
    inactive = effect(history(game))
    assert inactive['instances'] == [{'id': 17, 'active': False, 'subject_count': 0,
                                      'owner_type': 'LOC_MODIFIER_OBJECT_PLAYER', 'local_subjects': []}]
    assert inactive['naval_unit_ids'] == []
    assert inactive['previous']['turn'] == 105
    conn.lua.execute('turn=107;instances={18,19}')
    assert effect(history(game))['instances'] == []


@pytest.mark.parametrize('change', ['turn=105', 'GameEffects.GetModifiers=nil',
                                    'instances={[2]=17}', 'active=nil'])
def test_missing_or_cross_turn_engine_data_keeps_separate_unit_evidence(change):
    conn = History()
    conn.before_core = change
    report = history(GameState(conn))
    assert report['status'] == 'partial'
    assert effect(report)['instances'] is None
    assert effect(report)['naval_unit_ids'] == [65537]


def test_ship_grant_is_visible_even_if_run_once_instance_disappeared():
    conn = History()
    conn.lua.execute("""
sight="GREATPERSON_LASKARINA_BOUBOULINA_ACTIVE_UNIT_BONUS"
link.GreatPersonIndividualType="GREAT_PERSON_INDIVIDUAL_LASKARINA_BOUBOULINA"
GameInfo.GreatPersonIndividuals[3].GreatPersonIndividualType=link.GreatPersonIndividualType
link.ModifierId=sight;grant.ModifierId=sight
grant.ModifierType="MODIFIER_PLAYER_UNIT_GRANT_ABILITY";grant.RunOnce=true
GameInfo.UnitAbilities[4].UnitAbilityType="ABILITY_LASKARINA_BOUBOULINA_BONUS_EXPERIENCE"
GameInfo.ModifierArguments=rows({{ModifierId=sight,Name="AbilityType",Value=GameInfo.UnitAbilities[4].UnitAbilityType}})
link.AttachmentTargetType="GREAT_PERSON_ACTION_ATTACHMENT_TARGET_UNIT_DOMAIN_MILITARY_IN_TILE"
instances={}
""")
    report = history(GameState(conn))
    assert effect(report)['ability'] == 'ABILITY_LASKARINA_BOUBOULINA_BONUS_EXPERIENCE'
    assert effect(report)['instances'] == []
    assert effect(report)['naval_unit_ids'] == [65537]


def test_unknown_ability_is_not_empty_and_session_reset_forgets_sample():
    conn = History()
    game = GameState(conn)
    history(game)
    game.reset_session()
    conn.lua.execute('turn=105;roster[1].abilities=nil')
    report = history(game)
    assert report['status'] == 'partial'
    assert effect(report)['naval_unit_ids'] is None
    assert 'previous' not in effect(report)
    assert effect(report)['instances'][0]['active'] is True


def test_foreign_page_never_triggers_local_modifier_scan():
    conn = History()
    page = history(GameState(conn), offset=1)
    assert len(page['data']['people']) == 1
    assert 'admiral_effects' not in page['data']['people'][0]
    assert conn.states == ['InGame']


def test_repeated_reads_keep_the_prior_turn_and_do_not_cross_worlds():
    conn = History()
    game = GameState(conn)
    history(game)
    conn.lua.execute('turn=105;roster[1].id=131073')
    current = effect(history(game))
    repeated = effect(history(game))
    assert repeated['previous'] == current['previous']
    assert repeated['previous']['naval_unit_ids'] == [65537]
    assert repeated['naval_unit_ids'] == [131073]
    conn.lua.execute('turn=106;GameConfiguration.GetValue=function()return 88 end')
    assert 'previous' not in effect(history(game))


def test_non_ability_modifier_has_instance_evidence_without_implied_ship_list():
    conn = History()
    conn.lua.execute("""
sight="GREATPERSON_LEIF_ERIKSON_ACTIVE"
grant.ModifierId=sight;link.ModifierId=sight
grant.ModifierType="MODIFIER_PLAYER_UNITS_ADJUST_VALID_TERRAIN"
Players[0].GetUnits=nil
""")
    record = effect(history(GameState(conn)))
    assert record['instances'][0]['active'] is True
    assert 'naval_unit_ids' not in record


def test_no_local_instance_does_not_erase_independent_ship_observation():
    conn = History()
    conn.lua.execute('instances={18,19}')
    record = effect(history(GameState(conn)))
    assert record['instances'] == []
    assert record['naval_unit_ids'] == [65537]


def test_shared_coal_reward_does_not_hide_leif_in_the_same_history_page():
    conn = History()
    conn.lua.execute("""
local timeline=Game.GetGreatPeople():GetPastTimeline()
local links={link}
for i,name in ipairs({"YI_SUN_SIN","FRANZ_VON_HIPPER"}) do
 local person="GREAT_PERSON_INDIVIDUAL_"..name
 GameInfo.GreatPersonIndividuals[i]={Index=i,GreatPersonIndividualType=person,GreatPersonClassType="GREAT_PERSON_CLASS_ADMIRAL"}
 links[#links+1]={GreatPersonIndividualType=person,ModifierId="GREATPERSON_GRANT_1_COAL_PER_TURN",
                  AttachmentTargetType="GREAT_PERSON_ACTION_ATTACHMENT_TARGET_UNIT_GREATPERSON"}
 timeline[#timeline+1]={Individual=i,Claimant=0,Turn=100+i}
end
Game.GetGreatPeople=function()return {GetPastTimeline=function()return timeline end} end
GameInfo.GreatPersonIndividualActionModifiers=rows(links)
""")
    people = history(GameState(conn))['data']['people']
    assert people[0]['admiral_effects'][0]['naval_unit_ids'] == [65537]
    assert all('admiral_effects' not in person for person in people[1:])


def test_incomplete_subjects_preserve_instance_status_without_inventing_an_empty_list():
    conn = History()
    conn.before_core = 'GameEffects.GetModifierSubjects=function()return {} end'
    report = history(GameState(conn))
    assert report['status'] == 'partial'
    instance, = effect(report)['instances']
    assert instance['active'] is True and instance['subject_count'] == 1
    assert instance['local_subjects'] is None


def test_other_players_subject_handles_are_excluded_and_partial_reads_do_not_replace_previous():
    conn = History()
    game = GameState(conn)
    conn.lua.execute("""
GameEffects.GetModifierSubjects=function()return {203,118} end
GameEffects.GetModifierSubjectCount=function()return 2 end
""")
    initial = effect(history(game))
    assert initial['instances'][0]['local_subjects'] == [{'object_id': 203, 'type': 'LOC_MODIFIER_OBJECT_UNIT', 'unit': {'unit_id': 65537, 'unit_type': 'UNIT_GALLEY', 'x': 24, 'y': 9}}]
    conn.lua.execute('turn=105;GameEffects.GetModifierSubjectCount=function()return 1 end')
    assert history(game)['status'] == 'partial'
    conn.lua.execute('turn=106;instances={}')
    assert effect(history(game))['previous']['turn'] == 104
    conn.lua.execute('turn=103')
    assert 'previous' not in effect(history(game))


def test_long_lived_trade_modifiers_attach_to_a_district_and_do_not_report_naval_abilities():
    conn = History()
    conn.lua.execute("""
local person=GameInfo.GreatPersonIndividuals[5].GreatPersonIndividualType
Game.GetGreatPeople=function()return {GetPastTimeline=function()return {{Individual=5,Claimant=0,Turn=101}} end} end
local links,defs={},{}
for id,kind in pairs({
 GREATPERSON_ZHENG_HE_ACTIVE="MODIFIER_PLAYER_ADJUST_TRADE_ROUTE_CAPACITY",
 GREATPERSON_ZHENG_HE_GOLD_FROM_INCOMING_FOREIGN_ROUTES="MODIFIER_SINGLE_CITY_ADJUST_TRADE_ROUTE_YIELD_FROM_OTHERS",
 GREATPERSON_ZHENG_HE_GOLD_TO_INCOMING_FOREIGN_ROUTES="MODIFIER_SINGLE_CITY_ADJUST_TRADE_ROUTE_YIELD_TO_OTHERS"
}) do
 links[#links+1]={GreatPersonIndividualType=person,ModifierId=id,AttachmentTargetType="GREAT_PERSON_ACTION_ATTACHMENT_TARGET_DISTRICT_IN_TILE"}
 defs[#defs+1]={ModifierId=id,ModifierType=kind,Permanent=1,RunOnce=1}
end
GameInfo.Modifiers=rows(defs)
GameInfo.GreatPersonIndividualActionModifiers=rows(links)
sight="GREATPERSON_ZHENG_HE_ACTIVE"
GameEffects.GetObjectType=function(obj)return obj==117 and "LOC_MODIFIER_OBJECT_DISTRICT" or "LOC_MODIFIER_OBJECT_PLAYER" end
Players[0].GetUnits=nil
""")
    report = history(GameState(conn))
    effects = report['data']['people'][0]['admiral_effects']
    assert len(effects) == 3
    assert all('naval_unit_ids' not in item for item in effects)
    assert effects[0]['instances'][0]['owner_type'] == 'LOC_MODIFIER_OBJECT_DISTRICT'
    assert effects[0]['instances'][0]['local_subjects'][0]['type'] == 'LOC_MODIFIER_OBJECT_PLAYER'


def test_movement_aura_sight_grant_and_earned_promotions_are_independent_ship_readings():
    conn = History()
    game = GameState(conn)
    conn.lua.execute("""
roster[1].abilities={4,7}
local aoe="GREATPERSON_MOVEMENT_AOE_MEDIEVAL_SEA"
GameInfo.GreatPersonIndividualBirthModifiers=rows({{GreatPersonIndividualType=link.GreatPersonIndividualType,ModifierId=aoe}})
GameInfo.ModifierArguments=rows({{ModifierId=sight,Name="AbilityType",Value="ABILITY_ERIKSON_NAVAL_SIGHT"},
 {ModifierId=aoe,Name="AbilityType",Value="ABILITY_GREAT_ADMIRAL_MOVEMENT"}})
GameInfo.Modifiers=rows({grant,{ModifierId=aoe,ModifierType=grant.ModifierType},
 {ModifierId="GREAT_GENERAL_MOVEMENT",ModifierType="MODIFIER_PLAYER_UNIT_ADJUST_MOVEMENT"},
 {ModifierId="ERIKSON_NAVAL_UNITS_SIGHT_RANGE",ModifierType="MODIFIER_PLAYER_UNIT_ADJUST_SIGHT"}})
""")
    first = history(game)
    ship, = first['data']['admiral_ships']
    assert ship['unit_id'] == 65537 and ship['unit_type'] == 'UNIT_GALLEY'
    assert ship['max_moves'] == 3 and ship['moves_remaining'] == 2
    assert ship['xp'] == 7 and ship['promotions'] == []
    assert ship['abilities'] == ['ABILITY_ERIKSON_NAVAL_SIGHT', 'ABILITY_GREAT_ADMIRAL_MOVEMENT']
    assert effect(first)['ability_modifiers'][0]['modifier_id'] == 'ERIKSON_NAVAL_UNITS_SIGHT_RANGE'
    assert effect(first)['ability_modifiers'][0]['modifier_type'] == 'MODIFIER_PLAYER_UNIT_ADJUST_SIGHT'
    aura, = first['data']['admiral_auras']
    assert aura['ability_modifiers'][0]['modifier_id'] == 'GREAT_GENERAL_MOVEMENT'
    assert aura['naval_unit_ids'] == [65537]
    conn.lua.execute('turn=105;roster[1].abilities={4};roster[1].max=2;roster[1].xp=25')
    next_ship, = history(game)['data']['admiral_ships']
    assert next_ship['previous']['turn'] == 104 and next_ship['previous']['max_moves'] == 3
    assert next_ship['abilities'] == ['ABILITY_ERIKSON_NAVAL_SIGHT']
    assert next_ship['max_moves'] == 2 and next_ship['xp'] == 25 and next_ship['promotions'] == []
    conn.lua.execute('turn=106;roster[1].promotions={9}')
    promoted, = history(game)['data']['admiral_ships']
    assert promoted['promotions'] == ['PROMOTION_EMBOLON']
    assert promoted['previous']['promotions'] == []
    conn.lua.execute('turn=107;roster[1].id=131073')
    replacement, = history(game)['data']['admiral_ships']
    assert 'previous' not in replacement


def test_unreadable_promotions_are_unknown_and_do_not_hide_movement_or_granted_ability():
    conn = History()
    conn.lua.execute('roster[1].promotions=nil')
    report = history(GameState(conn))
    assert report['status'] == 'partial'
    ship, = report['data']['admiral_ships']
    assert ship['promotions'] is None and ship['max_moves'] == 3
    assert effect(report)['naval_unit_ids'] == [65537]


@pytest.mark.parametrize("missing", ["GreatPersonIndividualBirthModifiers", "UnitAbilityModifiers"])
def test_partial_rules_preserve_known_retirement_and_no_empty_child_claim(missing):
    conn = History()
    conn.lua.execute(f"GameInfo.{missing}=nil")
    report = history(GameState(conn))
    assert report["status"] == "partial"
    assert effect(report)["naval_unit_ids"] == [65537]
    assert effect(report)["instances"][0]["active"] is True
    if missing == "UnitAbilityModifiers":
        assert effect(report)["ability_modifiers"] is None


def test_read_error_on_one_ship_preserves_another_ships_readings():
    conn = History()
    conn.lua.execute("roster[3]=ship(131073,1);roster[3].abilities=nil")
    report = history(GameState(conn))
    assert report["status"] == "partial" and effect(report)["naval_unit_ids"] is None
    first, second = report["data"]["admiral_ships"]
    assert first["unit_id"] == 65537 and "ABILITY_ERIKSON_NAVAL_SIGHT" in first["abilities"]
    assert second["unit_id"] == 131073 and second["abilities"] is None
    assert second["promotions"] == []


def test_grant_and_ability_instances_have_separate_lifetimes_and_preserve_prior_ship_readings():
    conn = History()
    game = GameState(conn)
    conn.lua.execute("""
GameInfo.Units[3]={UnitType="UNIT_GREAT_ADMIRAL",Domain="DOMAIN_SEA",FormationClass="FORMATION_CLASS_CIVILIAN"}
roster[3]=ship(6094862,3)
GameEffects.GetModifierDefinition=function(id)return {Id=id==19 and "ERIKSON_NAVAL_UNITS_SIGHT_RANGE" or sight}end
GameEffects.GetModifierActive=function(id)return id==19 end
""")
    first = history(game)
    assert [ship["unit_id"] for ship in first["data"]["admiral_ships"]] == [65537]
    reward = effect(first)
    assert reward["instances"][0]["active"] is False
    child, = reward["ability_modifiers"]
    assert child["instances"][0]["active"] is True
    conn.lua.execute('turn=105;roster[1].GetMaxMoves=nil;instances={19}')
    incomplete = history(game)
    assert incomplete["status"] == "partial"
    assert effect(incomplete)["instances"] == []
    assert incomplete["data"]["admiral_ships"][0]["max_moves"] is None
    conn.lua.execute('turn=106;roster[1]=ship(65537,1);instances={}')
    later = history(game)
    assert later["data"]["admiral_ships"][0]["previous"]["turn"] == 104
    assert effect(later)["previous"]["ability_modifiers"][0]["instances"][0]["id"] == 19
    assert effect(later)["ability_modifiers"][0]["instances"] == []


def test_information_age_movement_argument_named_modifier_id_is_not_an_ability_grant():
    conn = History()
    conn.lua.execute("""
local person="GREAT_PERSON_INDIVIDUAL_CLANCY_FERNANDO"
local id="GREATPERSON_MOVEMENT_AOE_INFORMATION_SEA"
GameInfo.GreatPersonIndividuals[3].GreatPersonIndividualType=person
GameInfo.GreatPersonIndividualBirthModifiers=rows({{GreatPersonIndividualType=person,ModifierId=id}})
GameInfo.Modifiers=rows({{ModifierId=id,ModifierType=grant.ModifierType}})
GameInfo.ModifierArguments=rows({{ModifierId=id,Name="ModifierId",Value="ABILITY_GREAT_ADMIRAL_MOVEMENT"}})
roster[1].abilities={7}
""")
    report = history(GameState(conn))
    aura, = report["data"]["admiral_auras"]
    assert "admiral.ability" in report["unknown_fields"]
    assert aura["ability"] is None and aura["naval_unit_ids"] is None
    assert report["data"]["admiral_ships"][0]["abilities"] == ["ABILITY_GREAT_ADMIRAL_MOVEMENT"]


def erikson_without_timeline():
    conn = History()
    conn.lua.execute("""
Game.GetGreatPeople=function()return {GetPastTimeline=function()return {} end}end
turn=186
GameInfo.Units[53]={UnitType="UNIT_CARAVEL",Domain="DOMAIN_SEA",FormationClass="FORMATION_CLASS_NAVAL"}
GameInfo.UnitAbilities[137]={Index=137,Hash=-1507659248,UnitAbilityType="ABILITY_ERIKSON_NAVAL_SIGHT"}
roster={ship(6029339,53),ship(6160412,53),ship(196608,2)}
roster[1].abilities={137};roster[2].abilities={137};roster[2].x=23;roster[3].abilities={}
instances={4185,4186,4187}
GameEffects.GetModifierDefinition=function(id)return {Id=id==4185 and sight or "ERIKSON_NAVAL_UNITS_SIGHT_RANGE"}end
GameEffects.GetModifierOwner=function(id)return ({[4185]=269,[4186]=4954,[4187]=4956})[id]end
GameEffects.GetObjectType=function(obj)return obj==269 and "LOC_MODIFIER_OBJECT_PLAYER" or "LOC_MODIFIER_OBJECT_UNIT" end
GameEffects.GetModifierSubjectCount=function(id)return id==4185 and 3 or 1 end
GameEffects.GetModifierSubjects=function(id)return id==4185 and {4950,4955,477} or {GameEffects.GetModifierOwner(id)}end
debugRows={
 [4950]="Unit: 6029339, Owner: 0, SubType: 0, SubValue: 0, Type: 53 Position: 24x9",
 [4954]="Unit: 6029339, Owner: 0, SubType: 1, SubValue: -1507659248, Type: 53 Position: 24x9",
 [4955]="Unit: 6160412, Owner: 0, SubType: 0, SubValue: 0, Type: 53 Position: 23x9",
 [4956]="Unit: 6160412, Owner: 0, SubType: 1, SubValue: -1507659248, Type: 53 Position: 23x9",
 [477]="Unit: 196608, Owner: 0, SubType: 0, SubValue: 0, Type: 2 Position: 24x9"}
GameEffects.GetObjectString=function(obj)return debugRows[obj] end
""")
    return conn


def test_engine_only_erikson_binds_each_ability_instance_without_fabricating_recruitment():
    conn = erikson_without_timeline()
    report = history(GameState(conn))
    assert report["status"] == "ready" and report["data"]["people"] == [] and report["total"] == 0
    match, = report["data"]["admiral_modifier_matches"]
    assert "claimant_id" not in match and match["individual_type"] == "GREAT_PERSON_INDIVIDUAL_LEIF_ERIKSON"
    assert match["instances"][0]["subject_count"] == 3
    child, = match["ability_modifiers"]
    assert child["active_naval_unit_ids"] == [6029339, 6160412]
    assert child["instances"][0]["owner_unit"]["unit_id"] == 6029339
    assert child["instances"][1]["local_subjects"][0]["unit"]["unit_id"] == 6160412
    conn.lua.execute('instances={4185}')
    grant_only, = history(GameState(conn))["data"]["admiral_modifier_matches"]
    assert grant_only["ability_modifiers"][0]["active_naval_unit_ids"] == []
    conn.lua.execute('instances={}')
    assert not history(GameState(conn))["data"].get("admiral_modifier_matches")


@pytest.mark.parametrize("before,after", [("6029339", "27"), ("Owner: 0","Owner: 1"), ("Type: 53","Type: 54"),
                                          ("24x9","25x9"), ("1507659248","1507659247")])
def test_changed_object_identity_never_binds_by_handle_name_or_slot(before, after):
    conn = erikson_without_timeline()
    conn.before_core = f'debugRows[4954]=debugRows[4954]:gsub("{before}","{after}")'
    report = history(GameState(conn))
    assert report["status"] == "partial"
    match, = report["data"]["admiral_modifier_matches"]
    child, = match["ability_modifiers"]
    assert child["instances"][0]["owner_unit"] is None
    assert child["active_naval_unit_ids"] is None
    assert child["instances"][1]["owner_unit"]["unit_id"] == 6160412


def test_missing_timeline_preserves_scoped_effects_and_rejects_foreign_or_changed_frames():
    conn = erikson_without_timeline()
    conn.lua.execute("Game.GetGreatPeople=nil")
    game = GameState(conn)
    observed = history(game)
    assert observed["status"] == "partial" and observed["data"]["people"] is None
    match, = observed["data"]["admiral_modifier_matches"]
    assert match["ability_modifiers"][0]["active_naval_unit_ids"] == [6029339, 6160412]
    conn.lua.execute("turn=187")
    later, = history(game)["data"]["admiral_modifier_matches"]
    assert later["previous"]["turn"] == 186
    assert later["previous"]["ability_modifiers"][0]["active_naval_unit_ids"] == [6029339, 6160412]
    assert not history(game, target_player=1)["data"].get("admiral_modifier_matches")
    conn.before_core = "turn=188"
    changed = history(game)
    assert "admiral.instances" in changed["unknown_fields"]
    assert not changed["data"].get("admiral_modifier_matches")


def test_no_candidate_is_reported_for_foreign_instances_and_ui_ability_alone():
    conn = erikson_without_timeline()
    conn.before_core = "GameEffects.GetObjectsPlayerId=function()return 1 end"
    report = history(GameState(conn))
    assert not report["data"].get("admiral_modifier_matches")
    assert not report["data"].get("admiral_ships")
    assert not report["data"].get("admiral_candidates")
