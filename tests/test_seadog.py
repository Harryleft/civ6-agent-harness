"""Sea Dog combat and prize observations through the public action, using isolated Lua 5.1."""
import asyncio

import pytest

from civ_api import server
from test_attack_mode_lua import AttackConn, state_for
from test_server import app_of, make_ctx

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def sea_dog():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType,unitInfo.Domain='UNIT_ENGLISH_SEADOG','DOMAIN_SEA'
enemyInfo.UnitType,enemyInfo.Domain='UNIT_FRIGATE','DOMAIN_SEA'
allowed.range=true
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_ENGLAND' end
""")
    return conn


def act(state):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 1245192, "attack", 19, 16))


def prize_battle(change=""):
    conn = sea_dog()
    conn.lua.execute("""
Events.UnitCaptured={Add=function(f) capture=f end,Remove=function() capture=nil end}
local prize=setmetatable({GetID=function() return 1703939 end,GetOwner=function() return 0 end,
 GetOriginalOwner=function() return 2 end},{__index=enemy})
Players[0].GetUnits=function()
 return {FindID=function() return unit end,Members=function()
   return ipairs({unit,hasShip and prize or nil})
 end}
end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 attacks=0
 if not noCombat then onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
   [1]={componentType=0,playerID=2,componentID=5111813}}) end
 if conflicting then onCombat({[0]={componentType=0,playerID=0,componentID=1245192},
   [1]={componentType=0,playerID=2,componentID=1337}}) end
 if capture then capture(2,victim or 5111813,2,captor or 0) end
 if not survives then Players[2].GetUnits=function()return {Members=function()return ipairs({})end}end end
 hasShip=not noShip
end
""" + change)
    return conn


def test_seadog_matches_combat_capture_and_new_friendly_ship():
    conn = prize_battle()
    result = act(state_for(conn))
    assert "PRIZE_SHIP_CAPTURED|UNIT_FRIGATE|unit:1703939" in result, result
    assert conn.operations == [("range", {"x": 19, "y": 16})]


@pytest.mark.parametrize("change", [
    "hasShip=true", "victim=5", "captor=3", "noCombat=true", "Events.UnitCaptured=nil",
    "noShip=true", "survives=true", "enemyInfo.Domain='DOMAIN_LAND'", "unitInfo.UnitType='UNIT_PRIVATEER'",
])
def test_seadog_never_infers_capture_from_disappearance_or_attack_consumption(change):
    conn = prize_battle(change)
    result = act(state_for(conn))
    assert "RANGE_ATTACK|" in result and "PRIZE_SHIP_CAPTURED" not in result, result
    assert len(conn.operations) == 1


def test_conflicting_defender_event_cannot_confirm_a_prize_or_replay_the_shot():
    conn = prize_battle("conflicting=true")
    state = state_for(conn)
    for _ in range(2):
        result = act(state)
        assert "OUTCOME_UNKNOWN" in result and "PRIZE_SHIP_CAPTURED" not in result
    assert len(conn.operations) == 1
