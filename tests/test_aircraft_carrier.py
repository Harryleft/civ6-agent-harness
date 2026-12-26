"""Native carrier roster, read through GameState and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_unit_upgrade_hint import UpgradeHintConn
from test_unit_rebase import RebaseConn, action


def carrier_roster():
    return UpgradeHintConn("""
allowed=false
GameInfo.Units[21]={UnitType='UNIT_AIRCRAFT_CARRIER',Domain='DOMAIN_SEA',AirSlots=2,
 Combat=65,RangedCombat=0,Bombard=0,Range=0}
GameInfo.Units[22]={UnitType='UNIT_FIGHTER',Domain='DOMAIN_AIR'}
slots, cx, remaining, damage, turn = 3, 20, 3, 0, 50
Game.GetCurrentGameTurn=function() return turn end
unit.GetName=function() return 'Carrier' end
unit.GetX=function() return cx end
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return remaining end
unit.GetMaxMoves=function() return 3 end
unit.GetDamage=function() return damage end
unit.IsReadyToMove=function() return remaining>0 end
unit.GetAirSlots=function() return slots end
function plane(id,owner)
 return setmetatable({GetID=function() return id end, GetOwner=function() return owner end,
  GetName=function() return 'Fighter' end, GetType=function() return 22 end}, {__index=unit})
end
fighter,other=plane(851974,0),plane(196615,0)
roster={unit,fighter,other}
Players[0].GetUnits=function() return {Members=function() return ipairs(roster) end} end
unit.GetAirUnits=function() return true,{fighter} end
ActivityTypes={ACTIVITY_INTERCEPT=8}
UnitManager.GetActivityType=function() return activity or 1 end
Map.GetPlot=function() return {} end
Units={GetUnitsInPlot=function() return roster end}
""")


def test_carrier_report_reads_native_capacity_and_membership_not_same_plot_or_base_slots():
    conn = carrier_roster()
    state = GameState(conn)
    carrier, fighter, other = asyncio.run(state.get_units())
    assert (carrier.unit_id, carrier.x, fighter.x, other.x) == (131073, 20, 20, 20)
    for compact in (False, True):
        report = narrate.narrate_units([carrier], compact=compact)
        assert 'aircraft:1/3' in report and 'owner:id 0:851974' in report
        assert '196615' not in report
    assert fighter.air_slots is None and fighter.carried_aircraft is None
    assert fighter.air_base == "carrier:131073" and other.air_base is None
    conn.lua.execute("activity=8")
    assert asyncio.run(state.get_units())[1].air_base is None
    conn.lua.execute('cx=21;remaining=0;damage=20;slots=2;unit.GetAirUnits=function() return true,{fighter,other} end')
    moved = asyncio.run(state.get_units())[0]
    assert (moved.x, moved.health, moved.ready_to_move) == (21, 80, False)
    assert moved.carried_aircraft == [(0, 851974), (0, 196615)]
    assert 'aircraft:2/2' in narrate.narrate_units([moved])
    conn.lua.execute('turn=51;remaining=3;unit.GetAirUnits=function() return false,nil end')
    new_turn = asyncio.run(state.get_units())[0]
    assert new_turn.ready_to_move and new_turn.carried_aircraft == []
    assert 'aircraft:0/2' in narrate.narrate_units([new_turn])
    conn.lua.execute('roster={fighter}')
    survivor, = asyncio.run(state.get_units())
    assert survivor.unit_id == 851974 and survivor.carried_aircraft is None
    assert conn.lua.eval('requests') == 0


@pytest.mark.parametrize('patch', [
    'unit.GetAirUnits=nil',
    'unit.GetAirUnits=function() return nil,nil end',
    'unit.GetAirUnits=function() return false,{fighter} end',
    'unit.GetAirUnits=function() return true,{[2]=fighter} end',
    'unit.GetAirUnits=function() return true,{fighter,fighter} end',
    'unit.GetAirUnits=function() return true,{fighter,plane(917510,0)} end',
])
def test_unreadable_carrier_manifest_is_not_empty(patch):
    conn = carrier_roster()
    conn.lua.execute(patch)
    carrier = asyncio.run(GameState(conn).get_units())[0]
    assert 'aircraft:unknown/3' in narrate.narrate_units([carrier])
    assert carrier.carried_aircraft is None


def test_capacity_missing_preserves_observed_aircraft_and_owner():
    conn = carrier_roster()
    conn.lua.execute('slots=nil;unit.GetAirUnits=function() return true,{fighter,plane(851974,1)} end')
    carrier = asyncio.run(GameState(conn).get_units())[0]
    assert 'aircraft:2/unknown' in narrate.narrate_units([carrier])
    assert carrier.carried_aircraft == [(0, 851974), (1, 851974)]


def add_ship(conn):
    conn.lua.execute("""
local plot=Map.GetPlot
Map.GetPlot=function(a,b)
 local p=plot(a,b)
 p.IsWater=function() return a==18 and b==18 end
 return p
end
GameInfo.Units[2]={UnitType='UNIT_AIRCRAFT_CARRIER',Domain='DOMAIN_SEA'}
carrierID,shipX,alive,aboard=131073,18,true,false
ship={GetID=function() return carrierID end,GetType=function() return 2 end,
 GetX=function() return shipX end,GetY=function() return 18 end,GetOwner=function() return 0 end,
 GetAirUnits=function() if aboard then return true,{unit} end return false,nil end}
Units={GetUnitsInPlot=function(p)
 if alive and p:GetX()==shipX and p:GetY()==18 then return {ship} end
 return {}
end}
UnitManager.GetUnit=function(o,i)
 if o==0 and i==6 then return unit end
 if o==0 and i==1 and alive then return ship end
end
""")
    return conn, GameState(conn)


@pytest.fixture
def landing(fast_action_confirmation):
    return add_ship(RebaseConn())


def test_coordinate_arrival_waits_for_native_landing_and_never_replays(landing):
    conn, state = landing
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert conn.lua.eval('x==18 and y==18 and moves==0')
    conn.lua.execute('aboard=true')
    result = action(state)
    assert result.startswith('REBASED|unit:851974|') and '|carrier:131073' in result
    assert conn.lua.eval('submissions') == 1


@pytest.mark.parametrize('change', [
    'alive=false', 'carrierID=196609', 'shipX=17', 'ship.GetAirUnits=nil',
    'ship.GetAirUnits=function() return true,{{GetID=function() return 917510 end,GetOwner=function() return 0 end}} end',
    'ship.GetAirUnits=function() return true,{{GetID=function() return 851974 end,GetOwner=function() return 1 end}} end',
])
def test_lost_ship_or_wrong_manifest_cannot_confirm_transfer(landing, change):
    conn, state = landing
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in action(state)
    conn.lua.execute('applyRebase();aboard=true;' + change)
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert conn.lua.eval('submissions') == 1


def test_carrier_replaced_during_target_check_does_not_receive_request(landing):
    conn, state = landing
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(...) carrierID=196609;return check(...) end
""")
    assert action(state).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('submissions') == 0


def test_native_carrier_permission_is_required_even_with_a_free_slot(landing):
    conn, state = landing
    conn.lua.execute('ship.GetAirSlots=function() return 3 end;allowed=false')
    assert 'CANNOT_REBASE' in action(state)
    assert conn.lua.eval('submissions') == 0
    conn.lua.execute("""
allowed=true;GameInfo.Units[1].IgnoreMoves=1;moves=0
local apply=applyRebase
function applyRebase() apply();aboard=true end
""")
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert '|carrier:131073' in action(state)
    assert conn.lua.eval('submissions') == 1


def test_native_target_exclusion_does_not_probe_an_unavailable_carrier(landing):
    conn, state = landing
    conn.lua.execute('targets={};Units.GetUnitsInPlot=function() error("not eligible") end')
    assert 'TARGET_NOT_ELIGIBLE' in action(state)
    assert conn.lua.eval('submissions') == 0


@pytest.mark.parametrize("replacement", [False, True])
def test_return_to_sea_requires_original_ship_even_when_plot_reports_aircraft(replacement, fast_action_confirmation):
    from test_air_actions import AirConn

    conn, state = add_ship(AirConn("return_to_base"))
    conn.lua.execute("GameInfo.Units[1].UnitType='UNIT_BIPLANE'")

    def send():
        return asyncio.run(state.air_action(851974, "return_to_base", 18, 18))

    assert "OUTCOME_UNKNOWN" in send()
    conn.lua.execute("aboard=true")
    if replacement:
        conn.lua.execute("carrierID=196609")
        assert "OUTCOME_UNKNOWN" in send()
    else:
        assert "effect:STATIONED" in send()
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("district", [True, False])
def test_land_base_requires_roster_and_exact_generation(district):
    conn = carrier_roster()
    conn.lua.globals().district = district
    conn.lua.execute('''
Units.GetUnitsInPlot=function() return {} end
GameInfo.Districts={[7]={DistrictType="DISTRICT_AERODROME"}}
GameInfo.Improvements={[4]={ImprovementType="IMPROVEMENT_AIRSTRIP",AirSlots=3}}
member=plane(917510,0)
local d={GetID=function()return 42 end,GetType=function()return 7 end,
 GetAirUnits=function() return true,{member} end}
Players[0].GetDistricts=function()return {FindID=function()return d end} end
Map.GetPlot=function()return {GetOwner=function()return 0 end,
 GetDistrictID=function()return district and 42 or -1 end,
 GetImprovementType=function()return 4 end,
 GetAirUnits=function()if not district then return {member} end end} end
''')
    state = GameState(conn)
    assert asyncio.run(state.get_units())[1].air_base is None
    conn.lua.execute("member=fighter")
    base = "DISTRICT_AERODROME" if district else "IMPROVEMENT_AIRSTRIP"
    assert asyncio.run(state.get_units())[1].air_base == base


def test_deck_order_does_not_change_snapshot_and_aircraft_budget_is_shown_once():
    conn = carrier_roster()
    conn.lua.execute("""
unit.GetAirUnits=function() return true,{fighter,other} end
GameInfo.Units[21].AntiAirCombat=50
unit.GetAntiAirCombat=function() return 55 end
fighter.GetAttacksRemaining=function()return 2 end
""")
    state = GameState(conn)
    carrier, fighter, _ = asyncio.run(state.get_units())
    assert (carrier.base_anti_air_strength, carrier.anti_air_strength) == (50, 55)
    assert fighter.air_base == "carrier:131073" and fighter.attacks_remaining == 2
    assert narrate.narrate_units([fighter]).count("attacks left:2") == 1
    conn.lua.execute("unit.GetAirUnits=function() return true,{other,fighter} end")
    assert asyncio.run(state.get_units())[0].carried_aircraft == carrier.carried_aircraft
