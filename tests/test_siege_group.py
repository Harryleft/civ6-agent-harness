"""Public siege observations, native eligibility and effect witnesses on Lua 5.1."""
import asyncio
import json

import pytest

from civ_api import GameState, narrate, observation_changes, observe_units_response
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_decision_context import read, response
from test_unit_attack_city import city_roster_conn
from test_unit_transforms import PromotionConn, TransformConn
from test_upgrade_replacement import ReplacementConn


ACTOR = 1245192
GUNS = ("UNIT_CATAPULT", "UNIT_TREBUCHET", "UNIT_BOMBARD", "UNIT_ARTILLERY", "UNIT_ROCKET_ARTILLERY")


def gun(kind="UNIT_ARTILLERY"):
    conn = city_roster_conn()
    conn.lua.globals().unitInfo.UnitType = kind
    conn.lua.execute("""
unitInfo.PromotionClass='PROMOTION_CLASS_SIEGE'
unit.GetName=function() return unitInfo.UnitType end
turn=113;Game.GetCurrentGameTurn=function() return turn end
nativeRange,nativeBombard=3,51
unit.GetRange=function() return nativeRange end
unit.GetBombardCombat=function() return nativeBombard end
x=22
Map.GetPlotDistance=function(sx,sy,tx,ty)
 if tx==19 and ty==16 then return sx-tx end
 return 99
end
GameInfo.UnitPromotions={
 PROMOTION_EXPERT_CREW={Index=31,UnitPromotionType='PROMOTION_EXPERT_CREW'},
 PROMOTION_FORWARD_OBSERVERS={Index=32,UnitPromotionType='PROMOTION_FORWARD_OBSERVERS'}}
owned={[31]=false,[32]=false}
unit.GetExperience=function() return {HasPromotion=function(_,idx) return owned[idx] end} end
""")
    return conn


@pytest.mark.parametrize("kind", GUNS)
def test_moved_gun_rechecks_native_permission_even_with_expert_crew(kind):
    conn = gun(kind)
    conn.lua.execute("moves=1;allowed[2]=false")
    state = state_for(conn)
    first, = asyncio.run(state.get_units())
    assert first.unit_type == kind and first.ranged_strength == 0 and not first.targets
    for compact in (True, False):
        text = narrate.narrate_units([first], compact=compact)
        assert "bombard:51 range:3" in text and "Expert Crew:no" in text and "Forward Observers:no" in text
    conn.lua.execute("owned[31]=true;owned[32]=true")
    armed, = asyncio.run(state.get_units())
    text = narrate.narrate_units([armed])
    assert "Expert Crew:yes" in text and "Forward Observers:yes" in text and not armed.targets
    assert "NATIVE_TARGET_REFUSED" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert not conn.operations
    conn.lua.execute("allowed[2]=true")
    assert asyncio.run(state.get_units())[0].targets == [
        "DISTRICT_CITY_CENTER@19,16(wall:100,garrison:200,owner:2,id:65536)"]
    assert "wall:100->70|garrison:200->200|owner:2->2" in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert conn.operations == [(2, {"x": 19, "y": 16})]
    assert not asyncio.run(state.get_units())[0].targets
    conn.lua.execute("turn=114;attacks=1;moves=2")
    assert asyncio.run(state.get_units())[0].targets


def test_missing_siege_stats_are_unknown_and_native_zero_is_preserved():
    conn = gun("UNIT_BOMBARD")
    conn.lua.execute("nativeRange=nil;nativeBombard=nil;owned[31]=0;owned[32]=nil")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    report = narrate.narrate_units([unit])
    assert "bombard:unknown range:unknown" in report
    assert "Expert Crew:unknown" in report and "Forward Observers:unknown" in report
    assert not unit.targets and not conn.operations
    conn.lua.execute("nativeBombard=0;nativeRange=2")
    assert "bombard:0 range:2" in narrate.narrate_units(asyncio.run(state.get_units()))


def test_support_range_change_without_a_legal_target_is_visible_across_turns():
    conn = gun("UNIT_ROCKET_ARTILLERY")
    conn.lua.execute("x=23;nativeRange=4;allowed[2]=false")
    state = state_for(conn)

    def decision_frame(turn):
        unit, = asyncio.run(state.get_units())
        assert not unit.targets
        rows = [line for line in conn.rows if line.startswith("UNITS_JSON|")]
        frame, _, _ = read(response({"units": rows}), view="structured")
        data = frame["sections"]
        frame["identity"]["turn"] = data["overview"]["data"]["turn"] = data["victory"]["data"]["turn"] = turn
        return frame

    before = decision_frame(113)
    conn.lua.execute("turn=114;nativeRange=3;allowed[2]=true")
    after = decision_frame(114)
    delta = observation_changes(before, after)["units"]["changed"][str(ACTOR)]
    assert [s["attack_range"] for s in delta["siege"]] == [4, 3]
    assert not conn.operations


@pytest.mark.parametrize("answer,reason", [
    ("false", "NATIVE_TARGET_REFUSED"), ("nil", "ATTACK_ELIGIBILITY_UNKNOWN"),
    ("1", "ATTACK_ELIGIBILITY_UNKNOWN"), ('error("unavailable")', "ATTACK_ELIGIBILITY_UNKNOWN"),
])
def test_city_eligibility_unknown_is_not_native_refusal(answer, reason):
    conn = gun("UNIT_CATAPULT")
    conn.lua.execute("moves=1;UnitManager.CanStartOperation=function() return " + answer + " end")
    state = state_for(conn)
    assert not asyncio.run(state.get_units())[0].targets
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert reason in result and result.outcome["status"] == "not_submitted"
    assert state.pending_action_summary is None and not conn.operations


@pytest.mark.parametrize("reach,reason", [
    ("2", "OUT_OF_RANGE"), ("nil", "ATTACK_RANGE_UNKNOWN"),
    ("3;allowed[2]=false", "NATIVE_TARGET_REFUSED"),
])
@pytest.mark.parametrize("phase", ["install", "preview"])
def test_support_lost_during_city_preflight_prevents_submission(reach, reason, phase):
    conn = gun("UNIT_ROCKET_ARTILLERY")
    conn.lua.execute("""
local add=Events.CombatVisEnd.Add
local simulate=CombatManager.SimulateAttackInto
Events.CombatVisEnd.Add=function(handler)
 add(handler)
 if 'PHASE'=='install' then nativeRange=REACH
 else
  CombatManager.SimulateAttackInto=function(...)
   nativeRange=REACH
   return simulate(...)
  end
 end
end
""".replace("REACH", reach).replace("PHASE", phase))
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert reason in result and not conn.operations and state.pending_action_summary is None


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('change', [
    '', 'turn=114', 'cityID=131072', 'unit.GetID=function() return 1310728 end',
    'UnitManager.GetUnit=function() return nil end',
])
def test_bombard_receipt_requires_same_city_and_actor_across_readbacks(change):
    conn = gun("UNIT_CATAPULT")
    conn.lua.execute("""
local send=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) send(...);wallHP=100 end
""")
    state = state_for(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.lua.execute('cityHP=187;' + change)
    result = asyncio.run(state.confirm_pending_action(wait=False))
    if change:
        assert 'OUTCOME_UNKNOWN' in result and state.pending_action_summary is not None
    else:
        assert 'wall:100->100|garrison:200->187|owner:2->2' in result
        assert state.pending_action_summary is None
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_expert_crew_promotion_requires_native_offer_and_ownership():
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_CATAPULT';u.GetName=function() return 'Catapult' end
local promo=GameInfo.UnitPromotions[14]
promo.UnitPromotionType='PROMOTION_EXPERT_CREW';promo.Name='Expert Crew'
GameInfo.UnitPromotions.PROMOTION_EXPERT_CREW=promo
GameInfo.UnitPromotions.PROMOTION_VOLLEY=nil
options={15}
""")
    state = state_for(conn)
    assert 'PROMOTED|' not in asyncio.run(state.promote_unit(196608, 'PROMOTION_EXPERT_CREW'))
    assert conn.lua.eval('#submissions') == 0
    conn.lua.execute('options={14};deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.promote_unit(196608, 'PROMOTION_EXPERT_CREW'))
    conn.lua.execute('applyPromotion()')
    assert 'PROMOTED|' in asyncio.run(state.confirm_pending_action(wait=False))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_catapult_interrupted_move_reports_actual_firing_position_only():
    from test_partial_move_witness import InterruptedMoveConn

    conn = InterruptedMoveConn()
    conn.lua.execute("GameInfo.Units[1].UnitType='UNIT_CATAPULT'")
    result = asyncio.run(state_for(conn).move_unit(786437, 42, 29))
    assert 'PATH_INTERRUPTED' in result and 'now_at:42,27' in result
    assert conn.lua.eval('submissions') == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_bombard_preview_above_garrison_hp_cannot_predict_a_city_kill():
    conn = gun("UNIT_CATAPULT")
    conn.lua.execute("""
cityHP=5
CombatManager.SimulateAttackInto=function(a,mode,tx,ty)
 return {attacker={id=a,strength=35,modifier=0,damage=0},
         defender={id=center:GetComponentID(),strength=25,modifier=0,damage=20}}
end
Events.CombatVisEnd.Fire=function() end
""")
    result = asyncio.run(state_for(conn).attack_unit(1245192, 19, 16))
    assert 'OUTCOME_UNKNOWN' in result and 'Est damage to defender: ~20' in result
    assert 'LIKELY KILL' not in result


@pytest.mark.usefixtures("fast_action_confirmation")
def test_trebuchet_delayed_wall_hit_then_next_turn_garrison_hit():
    conn = gun("UNIT_TREBUCHET")
    conn.lua.execute("""
local simulate=CombatManager.SimulateAttackInto
CombatManager.SimulateAttackInto=function(actor,mode,px,py)
 record_preview(mode);return simulate(actor,mode,px,py)
end
wallHP=30
function hit()
 attacks=0;moves=0
 if wallHP>0 then wallHP=0 else cityHP=cityHP-17 end
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=unit:GetID()},
  [1]={componentType=2,playerID=cityOwner,componentID=7}})
end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 if turn==114 then hit() end
end
""")
    state = state_for(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.targets == ["DISTRICT_CITY_CENTER@19,16(wall:30,garrison:200,owner:2,id:65536)"]
    assert asyncio.run(state.attack_unit(unit.unit_id, 19, 16)).outcome["status"] == "unknown"
    conn.lua.execute("hit()")
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "wall:30->0|garrison:200->200|owner:2->2" in result
    assert not asyncio.run(state.get_units())[0].targets and len(conn.operations) == 1
    conn.lua.execute("turn=114;attacks=1;moves=2")
    result = asyncio.run(state.attack_unit(unit.unit_id, 19, 16))
    assert "wall:0->0|garrison:200->183|owner:2->2" in result
    assert conn.operations == [(2, {"x": 19, "y": 16})] * 2
    assert set(conn.previews) == {"Bombard"} and conn.lua.eval("x") == 22


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("source,target,resource,quote", [
    ("UNIT_TREBUCHET", "UNIT_BOMBARD", "RESOURCE_NITER", 10),
    ("UNIT_BOMBARD", "UNIT_ARTILLERY", "RESOURCE_OIL", 1),
])
def test_bombard_upgrade_obeys_current_quote_and_replacement_identity(source, target, resource, quote):
    conn = ReplacementConn()
    native = conn.lua.globals()
    native.source, native.target, native.resource, native.quote = source, target, resource, quote
    conn.lua.execute("""
GameInfo.Units[28].UnitType=source;GameInfo.Units[47].UnitType=target
GameInfo.Units_XP2={}
GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_NITER'},[9]={Index=9,ResourceType='RESOURCE_OIL'}}
local index=resource=='RESOURCE_OIL' and 9 or 7
stock=quote-1;deferred=true
u.GetUpgradeResourceCost=function() return index,quote end
Players[0].GetResources=function() return {GetResourceAmount=function(_,i)
 assert(i==index);return stock end} end
""")
    state = GameState(conn)
    assert "INSUFFICIENT_RESOURCE" in asyncio.run(state.upgrade_unit(655363))
    assert conn.lua.eval("#submissions") == 0 and state.pending_action_summary is None
    conn.lua.execute("stock=quote")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(655363))
    conn.lua.execute("applyReplacement();stock=0")
    result = asyncio.run(state.upgrade_unit(655363))
    assert result.startswith("UPGRADED|unit:1245193|") and "old_unit:655363" in result
    assert f"resource_quote:{quote},resource_net_change:-{quote}" in result
    assert conn.lua.eval("#submissions") == 1 and state.pending_action_summary is None


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("event,confirmed", [("0,1245192", True), ("0,1310728", False)])
def test_bombard_disappearance_needs_matching_removal_event(event, confirmed):
    conn = city_roster_conn()
    conn.lua.execute("""
UnitManager.GetUnit=function() if not gone then return unit end end
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params);gone=true
 Events.CombatVisEnd.Fire({[0]={componentType=0,playerID=0,componentID=1245192},
                           [1]={componentType=2,playerID=2,componentID=7}})
 Events.UnitRemovedFromMap.Fire(REMOVAL)
end
""".replace("REMOVAL", event))
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    if confirmed:
        assert "attacker_hp:100->0" in result and "owner:2->2" in result
    else:
        assert "OUTCOME_UNKNOWN" in result and state.pending_action_summary is not None
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
def test_moved_gun_needs_native_target_permission_and_retries_only_the_read():
    conn = CandidateAttackConn()
    conn.lua.execute('''
unitInfo.UnitType='UNIT_ARTILLERY';unitInfo.PromotionClass='PROMOTION_CLASS_SIEGE'
unitInfo.RangedCombat=0;unitInfo.Bombard=80;moves=1
allowed.range=false
''')
    state = state_for(conn)
    denied = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'RANGED_TARGET_UNAVAILABLE' in denied and not conn.operations
    conn.lua.execute('allowed.range=true')
    conn.stop_ambiguous_read = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(1245192, 19, 16))
    conn.stop_ambiguous_read = False
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert 'damage dealt:5' in result and conn.previews == ['Bombard']
    assert conn.operations == [('range', {'x': 19, 'y': 16})]
    assert state.pending_action_summary is None


def test_unit_bombard_distinguishes_panel_strength_preview_and_final_damage():
    conn = CandidateAttackConn()
    conn.lua.execute('''
unitInfo.UnitType='UNIT_ROCKET_ARTILLERY';unitInfo.RangedCombat=0;unitInfo.Bombard=101
unitInfo.PromotionClass='PROMOTION_CLASS_SIEGE'
turn=113;Game.GetCurrentGameTurn=function() return turn end
allowed.range=true
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
 local result=simulate(...);result.attacker.strength=86;result.defender.damage=4;return result
end
''')
    state = state_for(conn)
    assert asyncio.run(state.get_units())[0].siege['bombard'] == 101
    preview = json.loads(asyncio.run(state.get_combat_preview(ACTOR, 19, 16)))
    assert preview['mode'] == 'BOMBARD' and preview['attacker']['strength'] == 86
    assert preview['damage_to_target'] == 4 and not conn.operations
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert 'damage dealt:5' in result and conn.operations == [('range', {'x': 19, 'y': 16})]
    conn.lua.execute('unit.GetID=function()return 1310728 end')
    assert 'UNIT_ID_CHANGED' in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert len(conn.operations) == 1


@pytest.mark.usefixtures('fast_action_confirmation')
@pytest.mark.parametrize('consumed', [False, True])
def test_hidden_defender_is_not_a_confirmed_kill(consumed):
    conn = CandidateAttackConn()
    conn.lua.globals().spent = consumed
    conn.lua.execute("""
unitInfo.UnitType='UNIT_ROCKET_ARTILLERY';unitInfo.RangedCombat=0;unitInfo.Bombard=101
unitInfo.PromotionClass='PROMOTION_CLASS_SIEGE'
turn=113;Game.GetCurrentGameTurn=function() return turn end
allowed.range=true
UnitManager.RequestOperation=function(_,op,params)
 record_operation(op,params)
 if spent then attacks=0 end
 PlayersVisibility[0].IsUnitVisible=function()return false end
end
""")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert 'damage dealt:' not in result
    if consumed:
        assert result.outcome['status'] == 'confirmed' and 'elimination unconfirmed' in result
    else:
        assert result.outcome['status'] == 'unknown' and state.pending_action_summary is not None
        conn.lua.execute('turn=114')
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.attack_unit(ACTOR, 19, 16))
    assert len(conn.operations) == 1


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("source,target", [(GUNS[0], GUNS[1]), (GUNS[3], GUNS[4])])
def test_in_place_siege_upgrade_needs_target_and_payment(source, target):
    conn = TransformConn()
    info = conn.lua.globals().GameInfo.Units
    info[1].UnitType, info[2].UnitType = source, target
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.upgrade_unit(196608))
    conn.lua.execute("u.type=targetType")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute("balance=balance-cost")
    assert "UPGRADED|unit:196608|type:1->2" in asyncio.run(state.upgrade_unit(196608))
    assert conn.lua.eval('#submissions') == 1


def test_legacy_roster_has_no_siege_claim_and_invalid_promotion_cannot_imply_ownership():
    conn = gun()
    asyncio.run(state_for(conn).get_units())
    frame, = [json.loads(line.split('|', 1)[1]) for line in conn.rows if line.startswith('UNITS_JSON|')]
    row, = frame["rows"]
    row[-1]["siege"]["expert_crew"] = 1
    assert not observe_units_response(["UNITS_JSON|" + json.dumps(frame)]).complete
    row.pop()
    legacy = observe_units_response(["UNITS_JSON|" + json.dumps(frame)])
    assert legacy.complete and legacy.value[0].siege is None
