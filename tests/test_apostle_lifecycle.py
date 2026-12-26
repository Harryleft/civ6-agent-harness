"""Apostle inquisition lifecycle under the offline POLICY_INQUISITION rule."""
import asyncio
import pytest
from civ_api import GameState
from test_launch_inquisition import InquisitionConn


class ChargeInquisitionConn(InquisitionConn):
    def __init__(self):
        super().__init__()
        # POLICY_INQUISITION spends one spread charge instead of the apostle.
        self.lua.execute("""
function applyLaunch()
 if emitStarted~=false then Events.UnitOperationStarted.Fire(0,3145737,-1128148313,0) end
 u.charges=u.charges-1
 if setFlag~=false then launched=true end
end
""")


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize("lose_reply", [False, True])
def test_launch_with_policy_confirms_one_charge_and_keeps_apostle(lose_reply):
    conn=ChargeInquisitionConn();state=GameState(conn);conn.lose_reply=lose_reply
    result=asyncio.run(state.launch_inquisition(3145737))
    if lose_reply:
        assert "OUTCOME_UNKNOWN" in result
        result=asyncio.run(state.launch_inquisition(3145737))
    assert result.startswith("INQUISITION_LAUNCHED|")
    assert "charges:3->2" in result
    assert "consumption confirmed" not in result
    assert conn.lua.eval("units[3145737]==u and u.charges==2 and launched")
    assert conn.lua.eval("#submissions")==1
    assert state.pending_action_summary is None


@pytest.mark.parametrize("patch", [
    "emitStarted=false", "setFlag=false", "u.charges=3", "u.charges=1",
    "u.charges=0", "u.charges=nil", "u.charges='2'",
    "Events.UnitRemovedFromMap.Fire(0,3145737)",
    "Players[0].GetUnits=function() return {FindID=function() return nil end} end",
])
def test_flag_alone_or_unconfirmed_charge_never_confirms_launch(patch):
    conn=ChargeInquisitionConn();state=GameState(conn)
    # Defer to keep permission at submission separate from result evidence.
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    if patch in ("emitStarted=false", "setFlag=false"):
        conn.lua.execute(patch+";applyLaunch()")
    else:
        conn.lua.execute("applyLaunch();"+patch)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval("#submissions")==1
    assert state.pending_action_summary is not None


def test_unknown_charge_can_recover_without_repeating_consuming_request():
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute("applyLaunch();u.charges=nil")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute("u.charges=2")
    assert asyncio.run(state.launch_inquisition(3145737)).startswith("INQUISITION_LAUNCHED|")
    assert conn.lua.eval("#submissions")==1


def test_pending_launch_blocks_promotion_spread_save_and_end_turn():
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    for action,args in [(state.promote_unit,(3145737,"PROMOTION_DEBATER")),
                        (state.spread_religion,(3145737,)),
                        (state.save_game,("apostle_pending",)), (state.end_turn,())]:
        assert "OUTCOME_UNKNOWN" in asyncio.run(action(*args))
    assert conn.lua.eval("#submissions")==1
    conn.lua.execute("applyLaunch()")
    assert asyncio.run(state.launch_inquisition(3145737)).startswith("INQUISITION_LAUNCHED|")
    assert state.pending_action_summary is None


@pytest.mark.parametrize("patch,restore", [
    ("turn=140", "turn=139"), ("u.id=3211273", "u.id=3145737"),
    ("u.religion=13", "u.religion=12"), ("u.kind=5", "u.kind=4"),
])
def test_observed_turn_or_identity_change_is_not_repaired_by_matching_charge(patch,restore):
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(patch)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(restore+";applyLaunch()")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval("#submissions")==1


def test_charge_change_while_installing_observers_refuses_without_submission():
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("""
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(f) add(f);u.charges=2 end
""")
    assert asyncio.run(state.launch_inquisition(3145737)).startswith("Error: UNIT_EFFECT_REFUSED|")
    assert conn.lua.eval("#submissions")==0
    assert state.pending_action_summary is None


@pytest.mark.parametrize("charges", [1,3])
def test_consumed_apostle_still_requires_removal_evidence(charges):
    conn=InquisitionConn();state=GameState(conn)
    conn.lua.execute(f"u.charges={charges}")
    result=asyncio.run(state.launch_inquisition(3145737))
    assert result.startswith("INQUISITION_LAUNCHED|")
    assert "Apostle consumption confirmed." in result
    assert conn.lua.eval("units[3145737]==nil")


@pytest.mark.parametrize("details,witness", [
    ("charges:3->3", "event+charges:3->3"),
    ("charges:3->1", "event+charges:3->1"),
    ("charges:1->0", "event+charges:1->0"),
    ("charges:3->2", "events+absent"),
    ("apostle:removed", "event+charges:3->2"),
])
def test_wire_parser_rejects_inconsistent_consumption_proof(details,witness):
    from civ_api import lua
    token="a"*32
    scope=f"{token}|3145737|0|12|CIVILIZATION_SUMERIA|-1896272000|139"
    rows=[f"UNIT_EFFECT_CONFIRMED|{token}|launch_inquisition|3145737|inquisition|12|{details}|at:34,24",
          f"INQUISITION_INGAME_WITNESS|{scope}|{witness}",
          f"INQUISITION_CORE_CONFIRMED|{scope}|false->true"]
    assert lua.parse_unit_effect_confirmation(rows,"launch_inquisition",3145737,token) is None


@pytest.mark.parametrize("charge", ["nil", "0", "-1", "'3'"])
def test_unreadable_or_empty_charge_baseline_refuses_without_consuming(charge):
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("u.charges="+charge)
    assert asyncio.run(state.launch_inquisition(3145737)).startswith("Error: UNIT_EFFECT_REFUSED|")
    assert conn.lua.eval("#submissions")==0
    assert state.pending_action_summary is None


def test_native_exception_after_launch_does_not_replay_or_claim_confirmation():
    conn=ChargeInquisitionConn();state=GameState(conn)
    conn.lua.execute("fail_request=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval("launched and u.charges==2")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval("#submissions")==1
    assert state.pending_action_summary is not None


def test_cancelled_transport_after_launch_keeps_original_receipt():
    class CancelledLaunchConn(ChargeInquisitionConn):
        async def execute_write(self,source):
            before=self.lua.eval("#submissions")
            rows=await super().execute_write(source)
            if not getattr(self,"cancelled",False) and self.lua.eval("#submissions")>before:
                self.cancelled=True
                raise asyncio.CancelledError()
            return rows
    conn=CancelledLaunchConn();state=GameState(conn)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(state.launch_inquisition(3145737))
    assert state.pending_action_summary is not None
    assert asyncio.run(state.launch_inquisition(3145737)).startswith("INQUISITION_LAUNCHED|")
    assert conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("slot,expected", [("41", "true"), ("-1", "false"), ("nil", "unknown")])
def test_inquisition_policy_observation_is_bound_to_submission_not_inferred_from_charges(slot, expected):
    conn = ChargeInquisitionConn()
    conn.lua.execute(f"""
GameInfo.Policies={{POLICY_INQUISITION={{Index=41}}}}
policy={slot}
Players[0].GetCulture=function() return {{
 GetNumPolicySlots=function() return 2 end,
 GetSlotPolicy=function(_,i) if i==0 then return 5 end;return policy end
}} end
deferred=true
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute("policy=5;applyLaunch()")
    result = asyncio.run(state.launch_inquisition(3145737))
    assert result.startswith("INQUISITION_LAUNCHED|")
    assert f"policy_inquisition_slotted_at_request:{expected}" in result
    assert "charges:3->2" in result and conn.lua.eval("#submissions") == 1


def test_apostle_roster_uses_current_religion_and_remaining_charges_after_slot_reuse():
    from test_unit_upgrade_hint import UpgradeHintConn

    conn = UpgradeHintConn("""
allowed=false
GameInfo.Units[21]={UnitType='UNIT_APOSTLE'}
GameInfo.Religions=function()
 local rows={{Index=9,ReligionType='RELIGION_TEST'},{Index=10,ReligionType='RELIGION_OTHER'}}
 local n=0;return function() n=n+1;return rows[n] end
end
id,faith,remaining=131073,9,4
unit.GetID=function() return id end
unit.GetReligionType=function() return faith end
unit.GetSpreadCharges=function() return remaining end
""")
    state = GameState(conn)
    original, = asyncio.run(state.get_units())
    assert (original.unit_id, original.religion, original.build_charges) == (131073, "RELIGION_TEST", 4)
    conn.lua.execute("id,faith,remaining=196609,10,1")
    current, = asyncio.run(state.get_units())
    assert current.unit_index == original.unit_index
    assert (current.unit_id, current.religion, current.build_charges) == (196609, "RELIGION_OTHER", 1)


@pytest.mark.parametrize("charges", [1, 2])
def test_apostle_spread_uses_original_religion_and_one_charge(charges):
    from test_unit_effect_confirmation import EffectConn

    conn = EffectConn("spread")
    conn.lua.execute(f"GameInfo.Units[3].UnitType='UNIT_APOSTLE';u.spreads={charges}")
    result = asyncio.run(GameState(conn).spread_religion(196608))
    assert result.startswith("RELIGION_SPREAD|")
    assert f"charges_remaining:{charges-1}" in result
    assert conn.lua.eval("units[196608]==nil") == (charges == 1)
    assert conn.lua.eval("#submissions") == 1


def test_apostle_free_promotion_uses_a_current_native_candidate():
    from test_unit_transforms import PromotionConn

    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_APOSTLE';xp=0
GameInfo.UnitPromotions[14].UnitPromotionType='PROMOTION_HEATHEN_CONVERSION'
GameInfo.UnitPromotions.PROMOTION_HEATHEN_CONVERSION=GameInfo.UnitPromotions[14]
""")
    result = asyncio.run(GameState(conn).promote_unit(196608, "PROMOTION_HEATHEN_CONVERSION"))
    assert result.startswith("PROMOTED|unit:196608|PROMOTION_HEATHEN_CONVERSION")
    assert conn.lua.eval("#submissions==1 and promotions[14]")
