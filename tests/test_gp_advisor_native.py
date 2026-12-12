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
city.GetDistricts=function()return {HasDistrict=function()return true end,GetDistrict=function()return district end}end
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
GameInfo.Districts.DISTRICT_THEATER=GameInfo.Districts[0]
city.GetYield=function()return 4.5 end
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
GameInfo.Districts.DISTRICT_SPACEPORT={Index=33}
city.GetDistricts=function()return {
 HasDistrict=function(_,kind)return kind==33 end,
 GetDistrict=function(_,kind)assert(kind==33);return district end}end
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Map.GetPlotByIndex=function(index)return {GetIndex=function()return index end,
 GetX=function()return district:GetX() end,GetY=function()return district:GetY() end}end
""")
    result = read(conn)
    assert result.target_district == "DISTRICT_SPACEPORT"
    assert result.cities[0].can_activate is True
    assert result.activation_plots == [(result.cities[0].district_x, result.cities[0].district_y)]
    assert "Spaceport" in narrate_gp_advisor(result)
