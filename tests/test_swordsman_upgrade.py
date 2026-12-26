"""Native swordsman upgrade advice and identity, with only the engine simulated."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_unit_upgrade_hint import UpgradeHintConn
from test_upgrade_commit import IRON
from test_upgrade_replacement import ReplacementConn


def swordsman_advice():
    return UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_SWORDSMAN'}
unit.GetName=function()return 'Swordsman' end
GameInfo.Units_XP2={}
GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_IRON'}}
UnitOperationResults={FAILURE_REASONS='failures'}
stock,amount,allowed=6,10,false
reasons={'LOC_MISSING_IRON'}
Locale.Lookup=function(k) if k=='LOC_MISSING_IRON' then return '缺少铁资源' end;return k end
UnitManager.CanStartCommand=function(actor,cmd,loose,details)
 assert(actor==unit and cmd==7 and not loose and details==true)
 return allowed,{[8]=target,failures=reasons}
end
unit.GetUpgradeResourceCost=function()return 7,amount end
Players[0].GetResources=function()return {GetResourceAmount=function(_,i)assert(i==7);return stock end} end
""")


def test_swordsman_blocked_quote_is_visible_but_never_an_order():
    conn = swordsman_advice()
    state = GameState(conn)
    unit, = asyncio.run(state.get_units())
    assert unit.can_upgrade is False
    assert (unit.upgrade_target, unit.upgrade_cost) == ("UNIT_MAN_AT_ARMS", 80)
    assert unit.upgrade_resource == dict(resource="RESOURCE_IRON", amount=10, available=6)
    assert unit.upgrade_reasons == ["缺少铁资源"]
    for compact in (False, True):
        report = narrate.narrate_units([unit], compact=compact)
        assert "upgrade blocked" in report and "缺少铁资源" in report
        assert "10 RESOURCE_IRON, stock 6" in report and "UNIT_MAN_AT_ARMS" in report
        assert "upgrade:UNIT_MAN_AT_ARMS" not in report and "**CAN UPGRADE" not in report
    conn.lua.execute("stock=10;allowed=true;reasons=nil")
    ready, = asyncio.run(state.get_units())
    assert ready.can_upgrade and ready.upgrade_resource["available"] == 10
    assert not ready.upgrade_reasons and "CAN UPGRADE" in narrate.narrate_units([ready])
    assert conn.lua.eval("requests") == 0


@pytest.mark.parametrize("missing", ["target=nil", "unit.GetUpgradeCost=nil", "amount=nil"])
def test_swordsman_refusal_survives_incomplete_quote_without_inventing_a_free_upgrade(missing):
    conn = swordsman_advice()
    conn.lua.execute(missing)
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.can_upgrade is False and unit.upgrade_reasons == ["缺少铁资源"]
    assert not unit.upgrade_target and unit.upgrade_resource is None
    report = narrate.narrate_units([unit])
    assert "缺少铁资源" in report and "0g" not in report
    assert conn.lua.eval("requests") == 0


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("turn_changed", [False, True])
def test_swordsman_delayed_replacement_keeps_original_request_and_charges_once(turn_changed):
    conn = ReplacementConn()
    conn.lua.execute(IRON + """
GameInfo.Units[28].UnitType='UNIT_SWORDSMAN'
GameInfo.Units[47].UnitType='UNIT_MAN_AT_ARMS'
amount,stock,deferred=10,10,true
""")
    state = GameState(conn)
    first = asyncio.run(state.upgrade_unit(655363))
    assert "OUTCOME_UNKNOWN" in first and conn.lua.eval("stock==10 and #submissions==1")
    if turn_changed:
        conn.lua.execute("turn=turn+1")
    conn.lua.execute("applyReplacement();stock=stock-amount")
    result = asyncio.run(state.upgrade_unit(655363))
    if turn_changed:
        assert "OUTCOME_UNKNOWN" in result and state.pending_action_summary is not None
        assert conn.lua.eval("#submissions==1 and stock==0")
        return
    assert result.outcome["status"] == "confirmed"
    assert result.outcome["data"]["request_id"] == first.outcome["data"]["request_id"]
    assert "unit:1245193|type:28->47,old_unit:655363,replacement:confirmed" in result
    assert "resource_quote:10,resource_net_change:-10" in result
    assert "UNIT_ID_CHANGED" in asyncio.run(state.upgrade_unit(655363))
    assert conn.lua.eval("#submissions==1 and stock==0 and upgradeListeners()==0")


def test_only_a_freshly_allowed_swordsman_quote_enters_the_plan():
    from civ_api import observation_changes, planning
    from test_decision_context import read, response

    conn = swordsman_advice()
    state = GameState(conn)

    def decision():
        asyncio.run(state.get_units())
        rows = [r for r in conn.rows if r.startswith("UNITS_JSON|")]
        frame, _, _ = read(response({"units": rows}), view="structured")
        plan = planning.optimize(frame, preferences={"purchases": True, "values": {"UNIT_MAN_AT_ARMS": 10}})
        return frame, plan["first_decisions"]

    conn.lua.execute("stock=10;reasons={'Outside friendly territory'}")
    blocked, choices = decision()
    assert choices == []  # Even with enough gold and iron.
    conn.lua.execute("allowed=true;reasons=nil")
    ready, choices = decision()
    assert [c["choice"] for c in choices] == ["upgrade:UNIT_MAN_AT_ARMS"]
    delta = observation_changes(blocked, ready)["units"]["changed"]["131073"]
    assert delta["upgrade_reasons"] == [["Outside friendly territory"], []]
    assert delta["can_upgrade"] == [False, True]
    assert conn.lua.eval("requests") == 0


def test_terminal_swordsman_has_no_stale_blocked_price_or_reasons():
    conn = swordsman_advice()
    conn.lua.execute("Game.GetWinningTeam=function()return 0 end")
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.game_over and not unit.can_upgrade and not unit.upgrade_target
    assert not unit.upgrade_reasons and unit.upgrade_resource is None
    assert "upgrade blocked" not in narrate.narrate_units([unit])
