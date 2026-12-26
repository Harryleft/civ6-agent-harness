import asyncio

import pytest

from test_attack_mode_lua import AttackConn, state_for


@pytest.fixture
def sortie():
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_AIRCRAFT_CARRIER'
unitInfo.Domain='DOMAIN_SEA'
unitInfo.RangedCombat=0
unit.GetDamage=function() return 97 end
enemyInfo.UnitType='UNIT_MISSILE_CRUISER'
enemyInfo.Domain='DOMAIN_SEA'
enemyHP=100
function plane(id)
 return {GetID=function() return id end,GetOwner=function() return 0 end,
         GetX=function() return x end,GetY=function() return y end,GetType=function() return 3 end}
end
GameInfo.Units[3]={UnitType='UNIT_BOMBER',Domain='DOMAIN_AIR'}
first,second=plane(851974),plane(196615)
roster={[1245192]=unit,[851974]=first,[196615]=second}
unit.GetAirUnits=function() return true,{first,second} end
Players[0].GetUnits=function() return {
 FindID=function(_,id) return roster[id] end,Members=function() return pairs(roster) end
} end
UnitManager.GetUnit=function(owner,slot)
 for id,u in pairs(roster) do if id%65536==slot then return u end end
end
PlayersVisibility[0].IsVisible=function() return not hidden end
function register(name)
 local ev={Fire=function(...) end}
 ev.Add=function(f) ev.Fire=f end
 ev.Remove=function(f) if ev.Fire==f then ev.Fire=nil end end
 Events[name]=ev
end
for _,name in ipairs({'Combat','CombatVisBegin','UnitKilledInCombat','UnitRemovedFromMap','UnitDamageChanged',
                      'UnitMoved','UnitTeleported','UnitOperationAdded'}) do register(name) end
CombatResultParameters.FINAL_DAMAGE_TO='final'
CombatResultParameters.MAX_HIT_POINTS='max'
battle={attacker={id=unit:GetComponentID(),damage=48,final=145,max=100},
        defender={id=enemy:GetComponentID(),damage=13,final=13,max=100}}
vis={[0]={componentType=0,playerID=0,componentID=1245192},
     [1]={componentType=0,playerID=2,componentID=5111813},x=19,y=16}
function removePlanes()
 roster[851974]=nil
 roster[196615]=nil
 Events.UnitRemovedFromMap.Fire(0,851974)
 Events.UnitRemovedFromMap.Fire(0,196615)
end
function resolve()
 Events.Combat.Fire(battle)
 Events.CombatVisBegin.Fire(vis)
 Events.UnitDamageChanged.Fire(2,5111813,13,0,100)
 Events.UnitDamageChanged.Fire(0,1245192,100,97,100)
 removePlanes()
 roster[1245192]=nil
 hidden=true
 Events.UnitRemovedFromMap.Fire(0,1245192)
 Events.UnitKilledInCombat.Fire(0,1245192,2,5111813)
 if onCombat then onCombat({[0]=vis[0],[1]=vis[1],x=-9999,y=-9999}) end
end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 if not deferred then resolve() end
end
""")
    return conn


@pytest.mark.usefixtures('fast_action_confirmation')
def test_carrier_sunk_on_attack_even_when_target_no_longer_visible(sortie):
    state = state_for(sortie)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert result.outcome["status"] == "confirmed", result
    assert "carrier_sunk:0:1245192" in result
    assert "0:851974:removed_with_carrier" in result
    assert "0:196615:removed_with_carrier" in result
    assert "target_killed" not in result and "damage dealt" not in result
    assert state.pending_action_summary is None
    assert len(sortie.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("change", [
    "battle.attacker.id.id=1310728",
    "battle.defender.id.player=3",
    "battle.attacker.final=99",
    "vis.x=20",
    "Events.CombatVisEnd.Add=function() end",
    "Events.UnitDamageChanged.Add=function() end",
    "Events.UnitKilledInCombat.Add=function(f) Events.UnitKilledInCombat.Fire=function() f(0,1245192,2,5177349) end end",
    "removePlanes=function() Events.Combat.Fire(battle) end",
    "removePlanes=function() onCombat({}) end",
    "removePlanes=function() Game.GetCurrentGameTurn=function() return 114 end end",
    "local run=resolve; resolve=function() run(); roster[1245192]=unit end",
    "local run=resolve; resolve=function() run(); __civmcpUnitAttack.invalid=true end",
])
def test_no_ship_loss_if_battle_window_or_identity_conflicts(sortie, change):
    sortie.lua.execute(change)
    state = state_for(sortie)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert "OUTCOME_UNKNOWN" in result
    assert "carrier_sunk" not in result and "removed_with_carrier" not in result
    assert len(sortie.operations) == 1


@pytest.mark.parametrize("change,expected", [
    ("unit.GetAirUnits=function() return false,{} end", "deck:empty"),
    ("unit.GetAirUnits=function() error('unavailable') end", "deck:unknown"),
    ("removePlanes=function() roster[851974]=nil end", "0:851974:absent_cause_unknown,0:196615:present"),
    ("local run=removePlanes; removePlanes=function() run(); Events.UnitRemovedFromMap.Fire(2,123) end",
     "0:851974:absent_cause_unknown,0:196615:absent_cause_unknown"),
    ("local run=removePlanes; removePlanes=function() run(); roster[851974]=first;roster[196615]=second end",
     "0:851974:unknown,0:196615:unknown"),
    ("local run=resolve; resolve=function() local late=removePlanes; removePlanes=function() end;run();late() end",
     "0:851974:absent_cause_unknown,0:196615:absent_cause_unknown"),
])
def test_ship_death_does_not_imply_its_planes_were_destroyed(sortie, change, expected):
    sortie.lua.execute(change)
    result = asyncio.run(state_for(sortie).attack_unit(8, 19, 16))
    assert "carrier_sunk:0:1245192" in result and expected in result, result
    assert "removed_with_carrier" not in result


@pytest.mark.parametrize("interruption", [
    "Events.UnitMoved.Fire(0,851974)",
    "Events.UnitTeleported.Fire(0,851974)",
    "Events.UnitOperationAdded.Fire(0,851974)",
    "Events.UnitKilledInCombat.Fire(0,851974,2,5111813)",
    "Events.UnitRemovedFromMap.Fire(0,851974)",
])
def test_independent_aircraft_event_excludes_only_that_plane(sortie, interruption):
    sortie.lua.execute("local run=removePlanes;removePlanes=function() " + interruption + ";run() end")
    result = asyncio.run(state_for(sortie).attack_unit(1245192, 19, 16))
    assert "0:851974:unknown,0:196615:removed_with_carrier" in result, result


def test_carrier_attack_rechecks_identity_after_reading_the_deck(sortie):
    sortie.lua.execute("unit.GetAirUnits=function() x=21;return true,{first} end")
    result = asyncio.run(state_for(sortie).attack_unit(8, 19, 16))
    assert "ATTACK_SCOPE_CHANGED" in result
    assert not sortie.operations


def test_carrier_sinking_after_lost_reply_uses_original_observation(sortie, tmp_path):
    from civ_api import server
    from test_crash_gameplay_effects import run_restarted

    result = run_restarted(tmp_path, sortie, lambda ctx: server.unit_action(ctx, 1245192, "attack", 19, 16),
                           lambda: len(sortie.operations))
    assert "carrier_sunk:0:1245192" in result
    assert "0:851974:removed_with_carrier,0:196615:removed_with_carrier" in result
    assert result.outcome["data"]["carrier_sunk"] is True
    assert "damage" not in result.outcome["data"]


@pytest.mark.usefixtures("fast_action_confirmation")
def test_late_carrier_receipt_confirms_original_sortie_without_resubmission(sortie):
    sortie.lua.execute("deferred=true")
    state = state_for(sortie)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.attack_unit(8, 19, 16))
    sortie.lua.execute("resolve()")
    result = asyncio.run(state.attack_unit(8, 19, 16))
    assert "carrier_sunk:0:1245192" in result
    assert result.count("removed_with_carrier") == 2
    assert len(sortie.operations) == 1 and state.pending_action_summary is None


@pytest.mark.parametrize("change", [
    "local run=removePlanes;removePlanes=function() run();Events.UnitDamageChanged.Fire(2,987654,40,0,100) end",
    "unit.GetAirUnits=function() return true,{plane(917510)} end",
    "unit.GetAirUnits=function() return true,{{GetID=function() return 851974 end,GetOwner=function() return 1 end}} end",
])
def test_nonadjacent_removal_or_other_deck_identity_never_proves_aircraft_loss(sortie, change):
    sortie.lua.execute(change)
    result = asyncio.run(state_for(sortie).attack_unit(1245192, 19, 16))
    assert "carrier_sunk:0:1245192" in result
    assert "removed_with_carrier" not in result


def test_sinking_preserves_independently_observed_target_damage(sortie):
    sortie.lua.execute("local run=resolve; resolve=function() run();hidden=false;enemyHP=87 end")
    result = asyncio.run(state_for(sortie).attack_unit(1245192, 19, 16))
    assert "carrier_sunk:0:1245192" in result
    assert "damage dealt:13" in result and "UNIT_MISSILE_CRUISER 87/100" in result


@pytest.mark.parametrize("change,expected", [
    ("", "0:851974:present:25:16:forced_rebase_reported"),
    ("target=917510", "0:851974:present:25:16"),
    ("noticeTurn=112", "0:851974:present:25:16"),
    ("valid=false", "0:851974:present:25:16"),
    ("kind='BASE_OVERRUN'", "0:851974:present:25:16"),
    ("kind='BASE_OVERRUN';missing=true", "0:851974:absent:base_overrun_reported"),
])
def test_sortie_reports_independent_aircraft_notices_and_final_position(sortie, change, expected):
    sortie.lua.execute("""
register("NotificationAdded")
PlayerComponentTypes={UNIT=1}
target,noticeTurn,valid,kind=851974,113,true,"FORCED_REBASE"
NotificationManager={Find=function() return {
 GetTypeName=function() return "NOTIFICATION_AIRCRAFT_"..kind end,
 GetAddedTurn=function() return noticeTurn end, IsTargetValid=function() return valid end,
 GetTarget=function() return 0,target,1 end} end}
function removePlanes()
 if missing then roster[851974]=nil
 else first.GetX=function() return 25 end;Events.UnitTeleported.Fire(0,851974) end
 Events.NotificationAdded.Fire(0,18)
 roster[196615]=nil
 Events.UnitRemovedFromMap.Fire(0,196615)
end
""" + change)
    result = asyncio.run(state_for(sortie).attack_unit(1245192, 19, 16))
    assert f"deck:{expected},0:196615:removed_with_carrier" in result, result
