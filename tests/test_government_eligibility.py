"""Current government eligibility must explain the native T57 free-window refusal."""

import pytest
from civ_api import public_reports
from test_player_choices import ChoiceConn


def connection(patch=""):
    conn = ChoiceConn()
    conn.lua.execute('''
Locale={Lookup=function(value)return value end}
PlayersVisibility={[0]={}}
Players[0].GetDiplomacy=function()return{HasMet=function()return false end}end
Players[0].GetTreasury=function()error("Government eligibility must not infer policy-unlock payment")end
local row=GameInfo.Governments.GOVERNMENT_OLIGARCHY
setmetatable(GameInfo.Governments,{__call=function()
 local done=false;return function()if not done then done=true;return row end end
end})
GameInfo.Government_SlotCounts=function()return function()end end
''' + patch)
    return conn


def report(conn):
    conn.rows.clear()
    conn.lua.execute(public_reports.build("governments"))
    result = public_reports.parse(conn.rows)
    assert conn.lua.eval("#submissions") == 0
    assert conn.lua.eval("considerationCalls") == 0
    return result


def test_unknown_current_government_does_not_apply_new_selection_only_refusals():
    value = report(connection("made=true;culture.GetCurrentGovernment=nil"))
    target = value["data"]["governments"][0]
    assert value["status"] == "partial"
    assert target["current"] is None
    assert target["can_select_now"] is None
    assert target["refusal_reasons"] == []


def test_keep_current_has_distinct_acknowledgment_eligibility():
    value = report(connection("government=2;eligible=false;made=true;civicCompleted=false;culture.RequestChangeGovernment=nil"))
    target = value["data"]["governments"][0]
    assert target["current"] is True
    assert target["can_select_now"] is True
    assert target["refusal_reasons"] == []
    assert value["data"]["can_change_now"] is False


def test_initial_selection_does_not_require_civic_completion():
    value = report(connection("government=-1;culture.CivicCompletedThisTurn=nil"))
    assert value["status"] == "partial"
    assert value["data"]["change_conditions"]["initial_selection"] is True
    assert value["data"]["change_conditions"]["free_change_window"] is True
    assert value["data"]["governments"][0]["can_select_now"] is True


@pytest.mark.parametrize("number", ["math.huge", "-math.huge", "0/0"])
def test_nonfinite_anarchy_interval_is_unknown_not_native_integer(number):
    value = report(connection(f"anarchyTurns=3;endTurn={number}"))
    assert value["status"] == "partial"
    assert "government.previous_anarchy_end_turn" in value["unknown_fields"]
    assert value["data"]["governments"][0]["previous_anarchy_end_turn"] is None
    assert value["data"]["governments"][0]["can_select_now"] is None


def test_current_government_counts_effective_policy_slots():
    value = report(connection("""
government=2
GameInfo.GovernmentSlots={[0]={GovernmentSlotType="SLOT_MILITARY"}}
culture.GetNumPolicySlots=function()return 2 end
culture.GetSlotType=function()return 0 end
"""))
    row = value["data"]["governments"][0]
    assert row["slots"] == [{"type": "SLOT_MILITARY", "count": 2}]
