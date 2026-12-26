"""Activation advice uses the native Great Person component and honest scope."""
import asyncio

from civ_api import GameState
from civ_api import narrate_gp_advisor
from test_city_yields import NativeConn


def connection():
    conn=NativeConn()
    conn.lua.execute('''
GameInfo.Units={[20]={Name='Scientist'}}
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}}
GameInfo.Districts.DISTRICT_CAMPUS=GameInfo.Districts[0]
local person={GetClass=function()return 3 end,GetActionCharges=function()return 1 end,
 GetActivationHighlightPlots=function()return {8}end}
unit={GetID=function()return 65541 end,GetType=function()return 20 end,
 GetX=function()return 6 end,GetY=function()return 9 end,GetName=function()return 'Scientist'end,
 GetGreatPerson=function()return person end}
UnitManager={GetUnit=function(owner,index)assert(owner==0 and index==5);return unit end}
Map.GetPlot=function()return {GetIndex=function()return 8 end}end
Map.GetPlotDistance=function()return 2 end
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_gp_advisor(5))


def test_unreadable_highlight_is_unknown_instead_of_all_targets_false():
    conn=connection();conn.lua.execute("unit.GetGreatPerson=function()return {GetClass=function()return 3 end,GetActionCharges=function()return 1 end,GetActivationHighlightPlots=function()error('unavailable')end}end")
    result=read(conn)
    assert result.cities[0].can_activate is None
    assert 'native highlight unknown' in narrate_gp_advisor(result)


def cultural_connection():
    conn=connection()
    conn.lua.execute('''
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_WRITER'
GameInfo.Districts[0].DistrictType="DISTRICT_THEATER"
GameInfo.Districts.DISTRICT_THEATER=GameInfo.Districts[0]
city.GetYield=function()return 4.5 end
unit:GetGreatPerson().GetIndividual=function()return 42 end
GameInfo.GreatPersonIndividuals={[42]={GreatPersonClassType='GREAT_PERSON_CLASS_WRITER',
 GreatWorkCollection={{GreatWorkObjectType='GREATWORKOBJECT_WRITING'}}}}
GameInfo.GreatWorkSlotTypes={[4]={GreatWorkSlotType='GREATWORKSLOT_WRITING'}}
GameInfo.GreatWork_ValidSubTypes=rows({{GreatWorkObjectType='GREATWORKOBJECT_WRITING',
 GreatWorkSlotType='GREATWORKSLOT_WRITING'}})
''')
    return conn


def test_unavailable_valid_cultural_slots_are_unknown_not_zero():
    conn=cultural_connection()
    result=read(conn)
    assert result.cities[0].slots_free==-1 and result.cities[0].slots_total==-1
    assert 'great work slots unknown' in narrate_gp_advisor(result)


def test_all_native_slots_are_scanned_without_a_fixed_six_slot_limit():
    conn=cultural_connection()
    conn.lua.execute('''
city.GetBuildings=function()return {HasBuilding=function()return true end,
 GetNumGreatWorkSlots=function(_,building)assert(building==1);return 8 end,
 GetGreatWorkSlotType=function(_,building,slot)assert(slot>=0 and slot<8);return 4 end,
 GetGreatWorkInSlot=function()return -1 end}end
''')
    result=read(conn)
    assert (result.cities[0].slots_free,result.cities[0].slots_total)==(8,8)


def test_great_person_highlight_outside_class_district_is_available_by_coordinates():
    conn=connection()
    conn.lua.execute("""
local p=unit:GetGreatPerson()
PlayersVisibility={[0]={IsRevealed=function()return true end}}
p.GetActivationHighlightPlots=function()return {42}end
Map.GetPlotByIndex=function(index)return {GetIndex=function()return index end,
 GetX=function()return 12 end,GetY=function()return 8 end}end
""")
    result=read(conn)
    assert result.cities[0].can_activate is False
    assert result.activation_plots == [(12, 8)]
    assert '(12,8)' in narrate_gp_advisor(result)


def test_individual_activation_district_overrides_scientist_class_default():
    conn = connection()
    conn.lua.execute("""
local p=unit:GetGreatPerson()
p.GetIndividual=function()return 147 end
GameInfo.GreatPersonIndividuals={[147]={ActionRequiresCompletedDistrictType="DISTRICT_SPACEPORT"}}
GameInfo.Districts.DISTRICT_SPACEPORT={Index=33,DistrictType="DISTRICT_SPACEPORT"}
GameInfo.Districts[33]=GameInfo.Districts.DISTRICT_SPACEPORT
district.GetType=function()return 33 end
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Map.GetPlotByIndex=function(index)return {GetIndex=function()return index end,
 GetX=function()return district:GetX() end,GetY=function()return district:GetY() end}end
""")
    result = read(conn)
    assert result.target_district == "DISTRICT_SPACEPORT"
    assert result.cities[0].can_activate is True
    assert result.activation_plots == [(result.cities[0].district_x, result.cities[0].district_y)]
    assert "Spaceport" in narrate_gp_advisor(result)


def test_native_replacement_district_is_bound_to_its_city_even_when_not_highlighted():
    conn = connection()
    conn.lua.execute("""
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_MERCHANT'
GameInfo.Districts.DISTRICT_COMMERCIAL_HUB={Index=6,DistrictType='DISTRICT_COMMERCIAL_HUB'}
GameInfo.Districts[29]={Index=29,DistrictType='DISTRICT_SUGUBA'}
GameInfo.DistrictReplaces.DISTRICT_SUGUBA={ReplacesDistrictType='DISTRICT_COMMERCIAL_HUB'}
district.GetType=function()return 29 end
city.GetDistricts=function()return {
 Members=function()return ipairs({district})end,
 HasDistrict=function(_,idx)return idx==29 end,
 GetDistrict=function(_,idx)if idx==29 then return district end end}end
""")
    for plots, expected in (("{8}", True), ("{}", False)):
        conn.lua.execute("unit:GetGreatPerson().GetActivationHighlightPlots=function()return " + plots + " end")
        result = read(conn)
        assert result.cities_known and len(result.cities) == 1
        observed, = result.cities
        assert (observed.city_id, observed.district_x, observed.district_y) == (65536, 8, 9)
        assert observed.can_activate is expected


def test_incomplete_or_unreadable_district_cannot_confirm_an_activation_city():
    for status in ("false", "nil", "0"):
        conn = connection()
        conn.lua.execute("complete=" + status)
        result = read(conn)
        assert not result.cities
        assert result.cities_known is (status == "false")


def test_highlight_sequence_with_a_hole_cannot_deny_activation():
    conn = connection()
    conn.lua.execute("""
PlayersVisibility={[0]={IsRevealed=function()return true end}}
unit:GetGreatPerson().GetActivationHighlightPlots=function()return {[2]=8}end
""")
    result = read(conn)
    assert result.activation_plots is None
    assert result.cities[0].can_activate is None
