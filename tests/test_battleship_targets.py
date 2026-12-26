"""Long-range naval fire across the map seam, using the native plot coordinates."""
import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import city_roster_conn


def battleship(*, city=False):
    conn = city_roster_conn() if city else CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_BATTLESHIP';unitInfo.Domain='DOMAIN_SEA'
unitInfo.Combat=60;unitInfo.RangedCombat=70;unitInfo.Bombard=0;unitInfo.Range=3
unitInfo.AntiAirCombat=90;unitInfo.BaseSightRange=2
enemyInfo.UnitType="UNIT_FRIGATE";enemyInfo.Domain="DOMAIN_SEA"
unit.GetName=function() return 'Battleship' end
x=0;allowed.range=true;spotted=true
PlayersVisibility[0].IsVisible=function() return spotted end
-- The target at (19,16) is three hexes west of (0,16) on this wrapped map.
local width=22
function Map.GetPlotXYWithRangeCheck(sx,sy,dq,dr,r)
 if math.max(math.abs(dq),math.abs(dr),math.abs(dq+dr))>r then return nil end
 local ty=sy+dr
 return Map.GetPlot((sx+dq+math.floor(ty/2)-math.floor(sy/2))%width,ty)
end
function Map.GetPlotDistance(sx,sy,tx,ty)
 if sy~=ty then return 99 end
 local dx=math.abs(sx-tx)%width
 return math.min(dx,width-dx)
end
""")
    return conn


@pytest.mark.parametrize('city', [False, True])
def test_third_hex_across_seam_uses_same_target_for_advice_and_fire(city):
    conn = battleship(city=city)
    state = state_for(conn)
    ship, = asyncio.run(state.get_units())
    assert (ship.unit_type, ship.unit_id, ship.base_anti_air_strength) == ('UNIT_BATTLESHIP', 1245192, 90)
    result = asyncio.run(state.attack_unit(ship.unit_id, 19, 16))
    if city:
        assert 'wall:100->70' in result and 'owner:2->2' in result
        expected = 'DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)'
    else:
        assert 'damage dealt:5' in result and conn.previews == ['Ranged']
        expected = 'UNIT_FRIGATE@19,16(6hp)'
    assert conn.operations == [(2 if city else 'range', {'x': 19, 'y': 16})]
    assert ship.targets == [expected]
    assert asyncio.run(state.get_units())[0].targets == []


def test_extended_naval_range_still_needs_spotting_and_attack_budget():
    conn = battleship()
    state = state_for(conn)
    conn.lua.execute('x=1')
    assert not asyncio.run(state.get_units())[0].targets
    conn.lua.execute('unit.GetRange=function() return 4 end;spotted=false')
    assert not asyncio.run(state.get_units())[0].targets
    assert 'TARGET_NOT_VISIBLE' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('spotted=true;attacks=0')
    assert not asyncio.run(state.get_units())[0].targets
    assert 'NO_ATTACKS_REMAINING' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert not conn.operations
    conn.lua.execute('Game.GetCurrentGameTurn=function() return 114 end;attacks=1')
    assert asyncio.run(state.get_units())[0].targets == ['UNIT_FRIGATE@19,16(6hp)']
    assert 'range:4 dist:4' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_delayed_shot_cannot_claim_a_kill_when_spotting_is_lost():
    conn = battleship()
    conn.lua.execute("""
UnitManager.RequestOperation=function(_,op,params) record_operation(op,params) end
""")
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert state.pending_action_summary is not None
    conn.lua.execute('attacks=0;spotted=false')
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'elimination unconfirmed' in result and 'damage dealt:' not in result
    assert len(conn.operations) == 1 and state.pending_action_summary is None
