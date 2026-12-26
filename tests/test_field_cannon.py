"""Field Cannon targets and upgrades through GameState and Lua 5.1 fake natives."""
import asyncio
import json
from pathlib import Path

import pytest

from civ_api import GameState
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_attack_city import city_roster_conn
from test_upgrade_replacement import ReplacementConn


@pytest.fixture(scope="module")
def cannon():
    path = Path(__file__).resolve().parents[1] / "civ6_knowledge/rules/combat.json"
    cards = json.loads(path.read_text(encoding="utf-8"))["cards"]
    return next(c["rule"]["facts"] for c in cards if c["id"] == "UNIT_FIELD_CANNON")


def field_conn(cannon, *, city=False):
    conn = city_roster_conn() if city else CandidateAttackConn()
    for key, value in cannon.items():
        conn.lua.globals().unitInfo[key] = value
    conn.lua.execute("unit.GetName=function()return 'Field Cannon' end;allowed.range=true;enemyHP=100")
    return conn


@pytest.mark.parametrize("origin, target, width", [(0, 18, 20), (19, 1, 20), (0, 2, 4)])
@pytest.mark.parametrize("city", [True, False])
def test_native_wrapped_target_at_max_range_can_be_used_directly(cannon, origin, target, width, city):
    conn = field_conn(cannon, city=city)
    conn.lua.globals().x, conn.lua.globals().tx = origin, target
    conn.lua.globals().width = width
    conn.lua.execute("""
local plot,unitsAt=Map.GetPlot,Map.GetUnitsAt
Map.GetPlot=function(px,py) return plot(px%width,py) end
Map.GetPlotDistance=function(ax,ay,bx,by)
 local dx=math.abs(ax%width-bx%width)
 return math.min(dx,width-dx)+math.abs(ay-by)
end
Map.GetPlotXYWithRangeCheck=function(ax,ay,dq,dr,r)
 if math.max(math.abs(dq),math.abs(dr),math.abs(dq+dr))>r then return nil end
 return Map.GetPlot(ax+dq+math.floor((ay+dr)/2)-math.floor(ay/2),ay+dr)
end
if city then
 city.GetX=function()return tx end
 center.GetX=city.GetX
 CityManager.GetCityAt=function(px,py) if px==tx and py==16 then return city end end
else
 enemy.GetX=function()return tx end
 Map.GetUnitsAt=function(px,py) if px==tx then return unitsAt(19,py) end end
end
""")
    state = state_for(conn)
    actor, = asyncio.run(state.get_units())
    assert actor.unit_type == "UNIT_FIELD_CANNON" and actor.unit_id == 1245192
    result = asyncio.run(state.attack_unit(actor.unit_id, target, 16))
    assert result.outcome["status"] == "confirmed", result
    assert ("wall:100->70" if city else "damage dealt:5") in result
    assert conn.operations == [(2 if city else "range", {"x": target, "y": 16})]
    assert len(actor.targets) == 1 and f"@{target},16(" in actor.targets[0]


def test_recheck_each_shot_and_next_turn_instead_of_assuming_one_attack(cannon):
    conn = field_conn(cannon)
    conn.lua.execute("attacks=2;turn=113;Game.GetCurrentGameTurn=function()return turn end")
    state = state_for(conn)
    for before in (2, 1):
        assert asyncio.run(state.get_units())[0].targets
        result = asyncio.run(state.attack_unit(1245192, 19, 16))
        assert result.outcome["status"] == "confirmed" and f"attacks_before:{before}" in result
    assert not asyncio.run(state.get_units())[0].targets
    assert "NO_ATTACKS_REMAINING" in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute("turn=114;moves=1;attacks=1")
    assert asyncio.run(state.get_units())[0].targets
    assert "damage dealt:5" in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert [op for op, _ in conn.operations] == ["range"] * 3


@pytest.mark.usefixtures("fast_action_confirmation")
def test_deferred_shot_does_not_turn_missing_defender_into_kill(cannon):
    conn = field_conn(cannon)
    conn.lua.execute("UnitManager.RequestOperation=function(_,op,p)record_operation(op,p)end")
    state = state_for(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute("enemy.GetX=function()return -9999 end")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute("attacks=0")
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "confirmed" and "elimination unconfirmed" in result
    assert "damage dealt:" not in result and len(conn.operations) == 1


@pytest.mark.parametrize("source, target", [
    ("UNIT_CROSSBOWMAN", "UNIT_FIELD_CANNON"),
    ("UNIT_FIELD_CANNON", "UNIT_MACHINE_GUN"),
])
def test_replacement_upgrade_binds_new_id_and_payment(source, target):
    conn = ReplacementConn()
    native = conn.lua.globals()
    native.GameInfo.Units[28].UnitType = source
    native.GameInfo.Units[47].UnitType = target
    balance = native.balance
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert "UPGRADED|unit:1245193" in result and "old_unit:655363,replacement:confirmed" in result
    assert native.units[655363] is None and native.balance == balance - native.cost
    assert native.GameInfo.Units[native.replacement.type].UnitType == target
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("permitted", [True, False])
def test_move_then_recheck_ranged_permission_from_new_position(cannon, permitted):
    conn = field_conn(cannon)
    conn.lua.globals().permitted = permitted
    conn.lua.execute("""
genericAllowed=true
UnitOperationMoveModifiers.MOVE_IGNORE_UNEXPLORED_DESTINATION=16384
Events.UnitOperationSegmentComplete={Add=function(f) segment=f end,Remove=function()segment=nil end}
Map.GetPlotDistance=function(ax,ay,bx,by)return math.abs(ax-bx)+math.abs(ay-by)end
local request=UnitManager.RequestOperation
UnitManager.RequestOperation=function(u,op,p)
 if op~='move' then return request(u,op,p) end
 record_operation(op,p);x,y,moves=p.x,p.y,moves-1;allowed.range=permitted
 segment(0,u:GetID(),177,9)
end
""")
    state = state_for(conn)
    assert "now_at:21,16" in asyncio.run(state.move_unit(1245192, 21, 16))
    actor, = asyncio.run(state.get_units())
    assert actor.moves_remaining == 1 and bool(actor.targets) == permitted
    result = asyncio.run(state.attack_unit(actor.unit_id, 19, 16))
    assert ("damage dealt:5" if permitted else "RANGED_TARGET_UNAVAILABLE") in result
    assert [op for op, _ in conn.operations] == (["move", "range"] if permitted else ["move"])
