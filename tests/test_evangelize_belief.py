"""Earn a belief and explicitly choose it in separate native operations."""
import asyncio

import pytest

from civ_api import GameState, parse_command, patch_runtime, server
from test_religion_belief_availability import query_conn
from test_server import make_ctx


@pytest.fixture
def apostle(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = query_conn()
    conn.lua.execute("""
created=4;pantheon=1;earned=2
religions={{Founder=0,Religion=4,Beliefs={10,20}}}
local belief=GameInfo.Beliefs[11]
belief.BeliefClassType="BELIEF_CLASS_ENHANCER"
u=units[196608];u.kind=6;u.faith=4;u.spreads=3
u.GetType=function(self)return self.kind end
u.GetReligionType=function(self)return self.faith end
u.GetSpreadCharges=function(self)return self.spreads end
Players[0].GetUnits=function()return {FindID=function(_,id)return units[id] end}end
GameInfo.Units={[6]={UnitType="UNIT_APOSTLE",EvangelizeBelief=true,SpreadCharges=3}}
GameInfo.UnitOperations.UNITOPERATION_EVANGELIZE_BELIEF={OperationType="UNITOPERATION_EVANGELIZE_BELIEF",Hash=123}
OperationResultsTypes={NO_TARGETS=0}
local function event()
 local handlers={}
 return {Add=function(f)handlers[f]=true end,Remove=function(f)handlers[f]=nil end,
 Fire=function(...)for f in pairs(handlers)do f(...)end end}
end
Events={UnitOperationStarted=event(),UnitRemovedFromMap=event()}
UnitManager.CanStartOperation=function(unit,op,unused,params,resultType)
 assert(unit==u and op==123 and unused==nil and params==false and resultType==0)
 if onCheck then onCheck() end
 return unit.allowed
end
function evangelize()
 Events.UnitOperationStarted.Fire(0,196608,123)
 earned=3
 units[196608]=nil
 Events.UnitRemovedFromMap.Fire(0,196608)
end
UnitManager.RequestOperation=function(unit,op,...)
 assert(unit==u and op==123 and select("#",...)==0)
 table.insert(submissions,{id=unit.id,op=op})
 if not deferred then evangelize() end
end
""")
    state = GameState(conn)
    return conn, make_ctx(game=state), state


def earn(ctx):
    return asyncio.run(server.unit_action(ctx, 196608, "evangelize_belief"))


def choose(ctx, belief="BELIEF_CHORAL"):
    return asyncio.run(server.add_belief(ctx, belief))


def test_apostle_to_explicit_selection(apostle):
    conn, ctx, state = apostle
    assert "Unspent belief slots: 0" in asyncio.run(server.get_religion_beliefs(ctx))
    result = earn(ctx)
    assert result.startswith("BELIEF_EARNED|unit:196608|religion:4|earned:2->3|")
    assert conn.lua.eval("#submissions==1 and #religions[1].Beliefs==2")
    report = asyncio.run(server.get_religion_beliefs(ctx))
    assert "Unspent belief slots: 1" in report and "BELIEF_CHORAL" in report
    assert "BELIEF_WORK" not in report
    assert choose(ctx).startswith("BELIEF_ADDED|religion:4|belief:BELIEF_CHORAL")
    assert conn.lua.eval("submissions[2].op==12 and submissions[2].params.belief==111 and submissions[2].params.insert==1")
    assert "Unspent belief slots: 0" in asyncio.run(server.get_religion_beliefs(ctx))
    assert choose(ctx).startswith("BELIEF_UNCHANGED|")
    assert conn.lua.eval("#submissions") == 2
    assert state.pending_action_summary is None


@pytest.mark.parametrize("patch", [
    "u.faith=3", "created=-1", "u.spreads=2", "u.allowed=nil", "u.allowed=false",
    "earned=4", "earned=nil", "religions[1].Founder=1", "religions[1].Beliefs={10,10}",
    "GameInfo.Units[6].EvangelizeBelief=false", "u.moves=0", "u.kind=1",
    "onCheck=function()u.faith=3 end", "onCheck=function()earned=3 end",
    "onCheck=function()u.spreads=2 end", "onCheck=function()religions[1].Beliefs={11,20}end",
])
def test_bad_or_changed_apostle_and_religion_refused(apostle, patch):
    conn, ctx, _ = apostle
    conn.lua.execute(patch)
    assert earn(ctx).startswith("Error:")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("patch", [
    "evangelize();earned=2", "evangelize();earned=4", "evangelize();created=3",
    "evangelize();religions[1].Beliefs={10,21}", "evangelize();turn=42", "evangelize();seed=7",
    "evangelize();units[196608]=u", "units[196608]=nil;earned=3;Events.UnitOperationStarted.Fire(0,196608,123)",
    "units[196608]=nil;earned=3;Events.UnitRemovedFromMap.Fire(0,196608)",
])
def test_evangelize_requires_removal_event_and_exact_earned_delta(apostle, patch):
    conn, ctx, state = apostle
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in earn(ctx)
    assert state.pending_recovery_facts["action"]["next_command"] == "unit evangelize-belief 196608"
    conn.lua.execute(patch)
    assert "OUTCOME_UNKNOWN" in earn(ctx)
    assert "OUTCOME_UNKNOWN" in choose(ctx)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("patch", [
    "earned=2", "takenBeliefs[11]=true", "tooMany[11]=true", "takenPantheon[11]=true",
    "created=5", "religions[1].Founder=1", "religions[1].Beliefs={10,10}", "earned=nil",
    "GameInfo.Beliefs[11].BeliefClassType='BELIEF_CLASS_PANTHEON'",
    "religion.IsTooManyForReligion=function()earned=2;return false end",
])
def test_no_spending_without_slot_and_legal_belief(apostle, patch):
    conn, ctx, _ = apostle
    conn.lua.execute("earned=3;" + patch)
    assert choose(ctx).startswith("Error:")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("patch", [
    "religions[1].Beliefs={10,11,21}", "religions[1].Beliefs={10,20,11,21}",
    "religions[1].Beliefs={10,20,11};earned=4", "religions[1].Beliefs={10,20,11};created=6",
    "religions[1].Beliefs={10,20,11};seed=2",
])
def test_choice_requires_exact_original_set_plus_requested_belief(apostle, patch):
    conn, ctx, _ = apostle
    conn.lua.execute("earned=3;deferredStages[1]=true")
    assert "OUTCOME_UNKNOWN" in choose(ctx)
    conn.lua.execute(patch)
    assert "OUTCOME_UNKNOWN" in choose(ctx)
    assert conn.lua.eval("#submissions") == 1


def test_lost_reply_does_not_duplicate_either_action(apostle):
    conn, ctx, state = apostle
    conn.lose_after = 1
    conn.lua.execute("deferred=true;deferredStages[2]=true")
    assert "OUTCOME_UNKNOWN" in earn(ctx)
    conn.lua.execute("evangelize()")
    assert earn(ctx).startswith("BELIEF_EARNED|")
    conn.lose_after = 2
    assert "OUTCOME_UNKNOWN" in choose(ctx)
    assert state.pending_recovery_facts["action"]["next_command"] == "religion add-belief BELIEF_CHORAL"
    conn.lua.execute("applyReligion(12,submissions[2].params)")
    assert "OUTCOME_UNKNOWN" in choose(ctx, "BELIEF_STEWARDSHIP")
    assert choose(ctx).startswith("BELIEF_ADDED|")
    assert conn.lua.eval("#submissions") == 2


@pytest.mark.parametrize("cmd,tool,args", [
    ("unit rock-band 196608", "get_rock_band_status", {"unit_id": 196608}),
    ("unit concert 196608 --dry-run", "unit_action", {"unit_id": 196608, "action": "concert"}),
    ("unit evangelize-belief 196608 --dry-run", "unit_action", {"unit_id": 196608, "action": "evangelize_belief"}),
    ("religion add-belief BELIEF_CHORAL --dry-run", "add_belief", {"belief_type": "BELIEF_CHORAL"}),
])
def test_explicit_cli_routes(cmd, tool, args):
    intent = parse_command(cmd)
    assert (intent.tool, intent.arguments) == (tool, args)
