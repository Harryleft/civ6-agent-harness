"""Public Guru area healing with native calls simulated in Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def guru():
    conn = EffectConn()
    conn.lua.execute("""
u.kind=4;u.spreads=0;u.heals=2;u.damage=25;u.GetGreatPerson=function()return nil end
u.GetReligiousHealCharges=function(self)return self.heals end
u.GetDamage=function(self)return self.damage end
u.GetMaxDamage=function()return 100 end
GameInfo.Units[4]={UnitType='UNIT_GURU',TrackReligion=true,ReligiousStrength=90}
GameInfo.Units[3].TrackReligion=true;GameInfo.Units[3].ReligiousStrength=100
GameInfo.Units[5]={UnitType='UNIT_WARRIOR_MONK',TrackReligion=true,ReligiousStrength=0}
GameInfo.UnitOperations.UNITOPERATION_RELIGIOUS_HEAL={OperationType='UNITOPERATION_RELIGIOUS_HEAL',Hash=57}
Events.UnitDamageChanged=event()
function addOther(id,owner,kind,x,y)
 local other={id=id,owner=owner,kind=kind,religion=5,x=x,y=y,damage=70}
 for _,key in ipairs({'GetID','GetOwner','GetType','GetReligionType','GetX','GetY','GetDamage','GetMaxDamage'}) do
  other[key]=u[key]
 end
 units[id]=other;return other
end
friend=addOther(196609,0,3,20,17)
far=addOther(196610,0,3,25,17)
monk=addOther(196611,0,5,20,17)
enemy=addOther(196612,1,3,18,17)
Players[0].GetTeam=function()return 0 end
Players[1]={GetTeam=function()return 1 end}
PlayersVisibility={[0]={IsVisible=function()return true end,IsUnitVisible=function(_,unit)return not unit.hidden end}}
local offsets={{1,0},{-1,0},{0,1},{0,-1},{1,1},{1,-1}}
Map.GetAdjacentPlot=function(x,y,dir)
 local d=offsets[dir+1]
 return {GetX=function()return x+d[1]end,GetY=function()return y+d[2]end}
end
MapLayers={ANY=-1}
Units={GetUnitsInPlotLayerID=function(x,y,layer)
 assert(layer==-1);local list={}
 for _,v in pairs(units) do if v.x==x and v.y==y then table.insert(list,v) end end
 return list
end}
UnitManager.CanStartOperation=function(unit,op,params,loose,results)
 assert(unit==u and op==57 and params==nil and loose==false and results==OperationResultsTypes.NO_TARGETS)
 return unit.allowed
end
function gain(v,newDamage)
 local old=v.damage;v.damage=newDamage
 Events.UnitDamageChanged.Fire(v.owner,v.id,newDamage,old)
end
function applyHeal()
 Events.UnitOperationStarted.Fire(0,196608,57)
 u.heals=u.heals-1
 if u.damage>0 then gain(u,0) end
 if friend.damage>0 then gain(friend,30) end
 if u.heals==0 then removeUnit() end
end
UnitManager.RequestOperation=function(unit,op,...)
 assert(unit==u and op==57 and select('#',...)==0)
 table.insert(submissions,{id=unit.id,op=op})
 if not deferred then applyHeal() end
 if fail_request then error('native interruption') end
end
""")
    return conn


def heal(state):
    return asyncio.run(server.unit_action(make_ctx(game=state), 196608, "religious_heal"))


def test_area_heal_reports_only_bound_hp_gains_with_original_religions():
    conn = guru()
    conn.lua.execute("local old=applyHeal;function applyHeal()old();gain(far,10);gain(enemy,20);gain(monk,10) end")
    result = heal(GameState(conn))
    assert result.outcome["status"] == "confirmed", result
    assert "charges_remaining:1" in result
    assert "0:196608:religion:4:75->100" in result
    assert "0:196609:religion:5:30->70" in result
    assert not any(str(uid) in result for uid in (196610, 196611, 196612))
    assert conn.lua.eval("#submissions==1 and u.heals==1 and u.spreads==0")


def test_healing_is_a_targetless_action_not_a_rest_order():
    intent = parse_command("unit religious-heal 196608 --dry-run")
    assert intent.dry_run and intent.tool == "unit_action"
    assert intent.arguments == {"action": "religious_heal", "unit_id": 196608}
    conn = guru()
    result = asyncio.run(server.unit_action(make_ctx(game=GameState(conn)), 196608, "religious_heal", 20, 17))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("setup", [
    "u.heals=0", "u.heals=nil", "u.heals=0.5", "u.GetReligiousHealCharges=nil",
    "u.kind=3", "u.owner=1", "u.id=262144", "u.religion=-1",
    "busy=true", "u.allowed=false", "u.allowed=nil", "u.allowed=1",
    "Events.UnitOperationStarted=nil", "Events.UnitRemovedFromMap=nil",
    "GameInfo.UnitOperations.UNITOPERATION_RELIGIOUS_HEAL=nil",
    "friend.damage=nil", "u.damage=0;friend.damage=0",
    "UnitManager.CanStartOperation=function()friend.religion=7;return true end",
])
def test_preflight_refuses_without_spending_a_charge(setup):
    conn = guru()
    conn.lua.execute(setup)
    state = GameState(conn)
    result = heal(state)
    assert result.outcome["status"] == "not_submitted", result
    assert conn.lua.eval("#submissions") == 0
    assert state.pending_action_summary is None


def test_healthy_guru_can_heal_adjacent_visible_teammates_without_inspecting_hidden_units():
    conn = guru()
    conn.lua.execute("""
u.damage=0;friend.damage=0;Players[1].GetTeam=function()return 0 end
hidden=addOther(196613,1,3,19,18);hidden.hidden=true
hidden.GetReligionType=function()error('hidden unit inspected')end
local old=applyHeal
function applyHeal()old();gain(enemy,20);gain(hidden,20) end
""")
    result = heal(GameState(conn))
    assert result.outcome["status"] == "confirmed", result
    assert "1:196612:religion:5:30->80" in result
    assert "0:196608:religion:" not in result and "196613" not in result


def test_pending_is_confirmed_once_after_deferred_effect_and_wrong_start():
    conn = guru()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    first = heal(state)
    assert first.outcome["status"] == "unknown"
    assert first.outcome["data"]["submitted"] and first.outcome["data"]["acknowledged"]
    conn.lua.execute("Events.UnitOperationStarted.Fire(0,262144,57);u.heals=1;gain(friend,30)")
    assert heal(state).outcome["status"] == "unknown"
    conn.lua.execute("Events.UnitOperationStarted.Fire(0,196608,57)")
    assert heal(state).outcome["status"] == "confirmed"
    assert state.pending_action_summary is None
    assert conn.lua.eval("#submissions==1 and Events.UnitOperationStarted.Count()==0 and Events.UnitDamageChanged.Count()==0")


@pytest.mark.parametrize("setup", [
    "u.heals=2", "u.heals=0", "u.heals=nil", "u.id=262144", "u.religion=7",
    "u.x=18", "u.kind=3", "units[196609]=nil", "friend.id=262145", "friend.x=21",
    "friend.religion=4", "friend.owner=1", "u.damage=25;friend.damage=70",
    "turn=42", "seed=999", "busy=true", "Events.UnitRemovedFromMap.Fire(0,196608)",
])
def test_unproven_effect_after_submission_stays_unknown_without_replay(setup):
    conn = guru()
    conn.lua.execute("local old=applyHeal;function applyHeal() old();" + setup + " end")
    state = GameState(conn)
    assert heal(state).outcome["status"] == "unknown"
    assert heal(state).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is not None


def test_final_charge_observes_self_before_removal_and_neighbor_after_removal():
    conn = guru()
    conn.lua.execute("u.heals=1")
    result = heal(GameState(conn))
    assert "charges_remaining:0|consumed:true" in result
    assert "0:196608:religion:4:75->100" in result
    assert "0:196609:religion:5:30->70" in result
    assert conn.lua.eval("units[196608]==nil and #submissions==1")


@pytest.mark.parametrize("event,confirmed", [
    ("Events.UnitDamageChanged.Fire(0,196608,0,25)", True),
    ("Events.UnitDamageChanged.Fire(0,196608,0,26)", False),
    ("Events.UnitDamageChanged.Fire(1,196608,0,25)", False),
    ("Events.UnitDamageChanged.Fire(0,262144,0,25)", False),
    ("", False),
])
def test_final_self_only_needs_original_damage_event_and_removal(event, confirmed):
    conn = guru()
    conn.lua.execute("""
friend.damage=0;u.heals=1
function applyHeal()
 Events.UnitOperationStarted.Fire(0,196608,57)
 """ + event + """
 removeUnit()
end
""")
    result = heal(GameState(conn))
    assert result.outcome["status"] == ("confirmed" if confirmed else "unknown")
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("missing", ["start", "removal", "absence", "last_charge"])
def test_disappearance_requires_last_charge_start_exact_removal_and_dual_absence(missing):
    conn = guru()
    conn.lua.globals().missing = missing
    conn.lua.execute("""
if missing~='last_charge' then u.heals=1 end
function applyHeal()
 if missing~='start' then Events.UnitOperationStarted.Fire(0,196608,57) end
 gain(friend,30)
 units[196608]=nil
 if missing=='absence' then Players[0].GetUnits=function()return {FindID=function() return u end}end end
 Events.UnitRemovedFromMap.Fire(0,missing=='removal' and 262144 or 196608)
end
""")
    assert heal(GameState(conn)).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("lost_reply", [True, False])
def test_transport_loss_and_native_exception_do_not_repeat_operation(lost_reply):
    conn = guru()
    conn.lose_reply = lost_reply
    conn.lua.globals().fail_request = not lost_reply
    state = GameState(conn)
    assert heal(state).outcome["status"] == "unknown"
    assert heal(state).outcome["status"] == ("confirmed" if lost_reply else "unknown")
    assert conn.lua.eval("#submissions==1 and u.heals==1")


@pytest.mark.parametrize("native,expected", [("true", "true"), ("false", "false"), ("nil", "unknown")])
def test_defense_reports_native_healing_eligibility_independently_of_charge_count(native, expected):
    from test_religion_defense import DefenseConn, query

    conn = DefenseConn()
    conn.lua.execute("""
GameInfo.Units[3]={UnitType='UNIT_GURU',TrackReligion=true,ReligiousStrength=90}
local g=makeUnit(196609,0,3,35,26);g.charges=0;g.GetReligiousHealCharges=function()return 2 end
ownUnits[#ownUnits+1]=g
GameInfo.UnitOperations={UNITOPERATION_RELIGIOUS_HEAL={OperationType='UNITOPERATION_RELIGIOUS_HEAL',Hash=57}}
OperationResultsTypes={NO_TARGETS=0}
UnitManager.CanStartOperation=function(unit,op,params,loose,result)
 assert(unit==g and op==57 and params==nil and loose==false and result==0)
 return """ + native + """
end
""")
    line, = [line for line in query(conn).splitlines() if "type=UNIT_GURU" in line]
    assert f"native_can_religious_heal={expected}" in line
    assert "religious_heal_charges=2" in line and conn.lua.eval("mutations") == 0


def test_start_for_another_religion_cannot_be_reused_after_restoration():
    conn = guru()
    conn.lua.execute("""
function applyHeal()
 u.religion=7;Events.UnitOperationStarted.Fire(0,196608,57);u.religion=4
 u.heals=1;gain(friend,30)
end
""")
    state = GameState(conn)
    assert heal(state).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1


def test_changed_recipient_invalidates_the_original_receipt_even_after_restoration():
    conn = guru()
    conn.lua.execute("local old=applyHeal;function applyHeal()old();friend.religion=7 end")
    state = GameState(conn)
    assert heal(state).outcome["status"] == "unknown"
    conn.lua.execute("friend.religion=5")
    assert heal(state).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 1


def test_successive_turns_recheck_eligibility_and_consume_only_the_remaining_charge():
    conn = guru()
    state = GameState(conn)
    assert "charges_remaining:1" in heal(state)
    conn.lua.execute("turn=turn+1;u.allowed=false;friend.damage=60")
    assert heal(state).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==1 and u.heals==1")
    conn.lua.execute("u.allowed=true")
    assert "charges_remaining:0|consumed:true" in heal(state)
    assert heal(state).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==2 and units[196608]==nil")
