"""Policy plans execute real Lua through GameState; only native APIs are faked."""
from civ_api import patch_runtime
import asyncio
import sys

import pytest
from lupa.lua51 import LuaRuntime, LuaError as NativeLuaError

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from civ_api import LuaError


@pytest.fixture(autouse=True)
def short_policy_confirmation(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", 0.1 if sys.platform == "win32" else 0.02)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", 0.001)


class PolicyConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.unlocks = []
        self.submissions = []
        self.receipt_mode = None
        self.lose_after = None
        self.cancel_after = None
        self.delayed_reads = 0
        self.reads = 0
        self.read_error = None
        native = self.lua.globals()
        native.print = lambda row: self.rows.append(str(row))
        native.record_unlock = lambda *args: self.unlocks.append(args)
        native.record_submission = lambda clears, adds: self.submissions.append((list(clears.values()), dict(adds)))
        self.lua.execute('''
turn,seed,busy=41,719665280,false
Game = {GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return turn end}
Game.IsAllowStrategicCommands=function()return true end
GameConfiguration={IsPaused=function()return false end,GetValue=function() return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return 'CIVILIZATION_SUMERIA' end}}
Locale = {Lookup=function(value) return value end}
PlayerOperations = {UNLOCK_POLICIES=-1118702092}
function applyUnlock()
 if GlobalParameters.GOVERNMENT_UNLOCK_WITH_FAITH~=0 then faithBalance=faithBalance-unlockCost
 else goldBalance=goldBalance-unlockCost end
 unlockCost=0;policyMade=false
end
UI = {IsGameCoreBusy=function() return busy end,RequestPlayerOperation=function(...)
 record_unlock(...)
 if not ignoreUnlock then applyUnlock() end
 if throwUnlock then error('native unlock failed after entry') end
end}
GameInfo = {Governments={[0]={GovernmentType='GOVERNMENT_TEST',Name='Test'},
 [2]={GovernmentType='GOVERNMENT_OLIGARCHY',Name='Oligarchy'}}}
local entries = {
    {Index=1,Hash=101,PolicyType='POLICY_NATURAL_PHILOSOPHY',GovernmentSlotType='SLOT_ECONOMIC'},
    {Index=2,Hash=102,PolicyType='POLICY_CIVIL_PRESTIGE',GovernmentSlotType='SLOT_ECONOMIC'},
    {Index=3,Hash=103,PolicyType='POLICY_DISCIPLINE',GovernmentSlotType='SLOT_MILITARY'},
    {Index=4,Hash=104,PolicyType='POLICY_URBAN_PLANNING',GovernmentSlotType='SLOT_ECONOMIC'},
    {Index=5,Hash=105,PolicyType='POLICY_DIPLOMATIC',GovernmentSlotType='SLOT_DIPLOMATIC'},
    {Index=6,Hash=106,PolicyType='POLICY_WILDCARD',GovernmentSlotType='SLOT_WILDCARD'},
    {Index=7,Hash=107,PolicyType='POLICY_GREAT_PERSON',GovernmentSlotType='SLOT_GREAT_PERSON'},
}
GameInfo.Policies = setmetatable({}, {__call=function()
    local i=0
    return function() i=i+1;return entries[i] end
end})
for _, entry in ipairs(entries) do
    entry.Name=entry.PolicyType;entry.Description=entry.PolicyType
    GameInfo.Policies[entry.Index]=entry
    GameInfo.Policies[entry.Hash]=entry
    GameInfo.Policies[entry.PolicyType]=entry
end
-- Deliberately nonordinal indices: slot types come from GovernmentSlots.
GameInfo.GovernmentSlots = {
    [10]={GovernmentSlotType='SLOT_ECONOMIC',AllowsAnyPolicy=0},
    [20]={GovernmentSlotType='SLOT_WILDCARD',AllowsAnyPolicy=1},
    [30]={GovernmentSlotType='SLOT_MILITARY',AllowsAnyPolicy=0},
    [40]={GovernmentSlotType='SLOT_DIPLOMATIC',AllowsAnyPolicy=0},
    [50]={GovernmentSlotType='SLOT_GREAT_PERSON',AllowsAnyPolicy=0},
}
slots = {[0]=3,[1]=4,[2]=1,[3]=5}
slotTypes = {[0]=30,[1]=10,[2]=10,[3]=20}
locked, obsolete, rejected = {}, {}, {}
numSlots = 4
unlockCost, goldBalance, faithBalance, policyMade = 140, 1000, 1000, false
GlobalParameters = {GOVERNMENT_UNLOCK_WITH_FAITH=0}
culture = {
    GetCostToUnlockPolicies=function() return unlockCost end,
    IsInAnarchy=function()return false end,
    PolicyChangeMade=function() return policyMade end,
    GetCurrentGovernment=function() return 0 end,
    GetNumPolicySlots=function() return numSlots end,
    GetSlotPolicy=function(_, slot) return slots[slot] end,
    GetSlotType=function(_, slot) return slotTypes[slot] end,
    IsPolicyUnlocked=function(_, key) return not locked[GameInfo.Policies[key].Index] end,
    IsPolicyObsolete=function(_, hash) return obsolete[GameInfo.Policies[hash].Index] == true end,
    CanSlotPolicy=function(_, index, slot)
        for _, active in pairs(slots) do if active==index then return false end end
        local policy=GameInfo.Policies[index]
        local definition=GameInfo.GovernmentSlots[slotTypes[slot]]
        return not locked[index] and not obsolete[index] and not rejected[index]
            and definition ~= nil and policy ~= nil
            and (definition.AllowsAnyPolicy==1 or definition.GovernmentSlotType==policy.GovernmentSlotType)
    end,
    RequestPolicyChanges=function(_, clears, adds)
        record_submission(clears, adds)
        if ignoreSubmission then return end
        for _, slot in ipairs(clears) do slots[slot]=-1 end
        for slot, hash in pairs(adds) do
            for _, policy in ipairs(entries) do
                if policy.Hash==hash then slots[slot]=policy.Index end
            end
        end
        if removeUntouched then slots[0]=-1 end
        if addUnexpectedSlot then numSlots=5;slots[4]=-1;slotTypes[4]=20 end
        policyMade=true
        if throwPolicy then error("native policy request failed after entry") end
    end,
}
Players = {[0]={IsTurnActive=function() return true end,IsAlive=function() return true end,
    GetCulture=function() return culture end,
    GetTreasury=function() return {GetGoldBalance=function() return goldBalance end} end,
    GetReligion=function() return {GetFaithBalance=function() return faithBalance end} end,
}}
''')

    async def execute_write(self, code):
        self.rows.clear()
        before = (len(self.unlocks), len(self.submissions))
        if self.submissions:
            self.reads += 1
            if self.read_error is not None:
                raise self.read_error
            if self.delayed_reads and self.reads >= self.delayed_reads:
                # Native API boundary advances its pending application on a
                # later frame; no second MCP policy submission is involved.
                clears, adds = self.submissions[0]
                for slot in clears:
                    self.lua.globals().slots[slot] = -1
                for slot, value in adds.items():
                    self.lua.globals().slots[slot] = self.lua.globals().GameInfo.Policies[value].Index
                self.delayed_reads = 0
        try:
            self.lua.execute(code)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc
        stage = ('unlock' if len(self.unlocks)>before[0] else
                 'policy' if len(self.submissions)>before[1] else None)
        if stage is not None and self.cancel_after == stage:
            self.cancel_after = None
            raise asyncio.CancelledError()
        if stage is not None and self.lose_after == stage:
            self.lose_after = None
            raise OSError('native ' + stage + ' ran; response lost')
        rows = [row for row in self.rows if row != '---END---']
        confirmations = [row for row in rows if row.startswith('POLICY_CONFIRMED|')]
        if confirmations:
            receipt = confirmations[0]
            if self.receipt_mode == 'missing': rows.remove(receipt)
            elif self.receipt_mode == 'partial': rows[rows.index(receipt)] = receipt.rsplit('|',1)[0]
            elif self.receipt_mode == 'malformed': rows[rows.index(receipt)] += '|extra'
            elif self.receipt_mode == 'duplicate': rows.append(receipt)
            elif self.receipt_mode == 'wrong_token': rows[rows.index(receipt)] = 'POLICY_CONFIRMED|wrong|SET'
            elif self.receipt_mode == 'wrong_phase': rows[rows.index(receipt)] = receipt.rsplit('|',1)[0]+'|READY'
        return rows

    def current_slots(self):
        return {index: self.lua.globals().slots[index] for index in range(self.lua.globals().numSlots)}


@pytest.mark.parametrize('mode', ['missing', 'partial', 'malformed', 'duplicate', 'wrong_token', 'wrong_phase'])
def test_missing_or_invalid_plan_receipt_cannot_claim_complete_verification(mode):
    conn = PolicyConn()
    conn.receipt_mode = mode
    result = asyncio.run(GameState(conn).set_policies({2: 'POLICY_CIVIL_PRESTIGE'}))
    assert 'OUTCOME_UNKNOWN' in result
    assert len(conn.unlocks) == len(conn.submissions) == 1


def test_readback_with_new_slots_reports_the_final_plan_unverified():
    conn = PolicyConn()
    conn.lua.execute('addUnexpectedSlot=true')
    result = asyncio.run(GameState(conn).set_policies({2: 'POLICY_CIVIL_PRESTIGE'}))
    assert 'OUTCOME_UNKNOWN' in result
    assert 'POLICY_LAYOUT_CHANGED' in result
    assert len(conn.unlocks) == len(conn.submissions) == 1


@pytest.mark.parametrize(('initial', 'assignments', 'unlocks', 'submissions'), [
    ('unlockCost=0;goldBalance=0', {2: 'POLICY_CIVIL_PRESTIGE'}, 0, 1),
    ('unlockCost=0;GlobalParameters=nil', {2: 'POLICY_CIVIL_PRESTIGE'}, 0, 1),
    ('goldBalance=0', {2: 'POLICY_NATURAL_PHILOSOPHY'}, 0, 0),
    ('unlockCost=nil', {3: 'POLICY_DIPLOMATIC'}, 0, 0),
    ('goldBalance=140', {2: 'POLICY_CIVIL_PRESTIGE'}, 1, 1),
    ('GlobalParameters.GOVERNMENT_UNLOCK_WITH_FAITH=1;goldBalance=0;faithBalance=140',
     {2: 'POLICY_CIVIL_PRESTIGE'}, 1, 1),
])
def test_policy_payment_only_for_an_affordable_changed_plan(initial, assignments, unlocks, submissions):
    conn = PolicyConn()
    conn.lua.execute(initial)
    result = asyncio.run(GameState(conn).set_policies(assignments))
    assert not result.startswith('Error'), result
    assert len(conn.unlocks) == unlocks
    assert len(conn.submissions) == submissions


@pytest.mark.parametrize(('initial', 'cost', 'currency', 'balance', 'text'), [
    ('goldBalance=139', 140, 'GOLD', 139, '140 GOLD'),
    ('unlockCost=0;goldBalance=0', 0, 'GOLD', 0, 'free'),
    ('GlobalParameters.GOVERNMENT_UNLOCK_WITH_FAITH=1;faithBalance=200', 140, 'FAITH', 200, '140 FAITH'),
    ('unlockCost=nil;GlobalParameters=nil', None, None, None, 'unknown'),
])
def test_policy_query_exposes_native_payment_facts_without_submitting(initial, cost, currency, balance, text):
    from civ_api import narrate_policies
    conn = PolicyConn()
    conn.lua.execute(initial)
    status = asyncio.run(GameState(conn).get_policies())
    assert status.policy_unlock_cost == cost
    assert status.policy_unlock_currency == currency
    assert status.policy_unlock_balance == balance
    assert text in narrate_policies(status)
    assert conn.unlocks == conn.submissions == []


@pytest.mark.parametrize('phase', ['unlock', 'policy'])
def test_native_throw_after_effect_keeps_original_stage_unknown_without_replay(phase):
    conn = PolicyConn(); state = GameState(conn); ctx = make_ctx(game=state)
    conn.lua.execute('throwUnlock=true' if phase=='unlock' else 'throwPolicy=true')
    plan = '2=POLICY_CIVIL_PRESTIGE'
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.set_policies(ctx,plan))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.set_policies(ctx,plan))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    assert len(conn.unlocks) == 1
    assert len(conn.submissions) == (phase=='policy')
    assert conn.lua.eval('goldBalance') == 860
    assert state.pending_action_blocks_mutations


def test_unchanged_legacy_empty_slot_is_a_zero_mutation_noop():
    conn = PolicyConn(); state = GameState(conn)
    conn.lua.execute("slots[3]=-1;unlockCost=nil;policyMade=true")
    assert asyncio.run(state.set_policies({3: "NONE"})).startswith("POLICIES_UNCHANGED|")
    assert conn.unlocks == conn.submissions == []


def test_zero_slots_cannot_accept_changed_policy_plan():
    conn = PolicyConn()
    conn.lua.execute("numSlots=0; unlockCost=0; policyMade=false")
    status = asyncio.run(GameState(conn).get_policies())
    assert not status.slots
    assert status.can_change_now is False
    assert status.change_reason == "NO_POLICY_SLOTS"


def test_policy_balance_just_below_unlock_cost_does_not_round_up():
    from civ_api import narrate_policies
    conn = PolicyConn()
    conn.lua.execute("unlockCost=1000;goldBalance=999.9999")
    status = asyncio.run(GameState(conn).get_policies())
    report = narrate_policies(status)
    assert "POLICY_UNLOCK_UNAFFORDABLE" in report
    assert "balance: 999.9999" in report


def test_policy_refusals_keep_the_inner_reason_and_recovery():
    conn = PolicyConn()
    for setup, reason in [("obsolete[2]=true", "POLICY_OBSOLETE"),
                          ("obsolete[2]=false;unlockCost=0;policyMade=true", "POLICIES_ALREADY_CHANGED")]:
        conn.lua.execute(setup)
        response = asyncio.run(GameState(conn).set_policies({2:"POLICY_CIVIL_PRESTIGE"}))
        assert response.outcome["data"]["reason"] == reason
        assert response.outcome["data"]["next_command"] == "policy show"
        assert "stack traceback" not in response
    assert not conn.unlocks and not conn.submissions


def test_noop_does_not_claim_effects_while_policy_slots_are_empty():
    conn = PolicyConn()
    conn.lua.execute("slots[3]=-1")
    outcome = asyncio.run(GameState(conn).set_policies({0:"POLICY_DISCIPLINE"}))
    assert "already active" not in outcome and "effects unverified" in outcome
    assert outcome.outcome["data"]["submitted"] is False
    assert not conn.unlocks and not conn.submissions


PLAN = {2: "POLICY_CIVIL_PRESTIGE"}


@pytest.mark.parametrize("damage", [
    "Players[0].IsTurnActive=function()return false end",
    "GameConfiguration.IsPaused=function()return true end",
    "Game.IsAllowStrategicCommands=function()return false end",
    "culture.IsInAnarchy=function()return true end",
    "PlayerOperations.UNLOCK_POLICIES=false",
    "UI.RequestPlayerOperation=nil",
])
def test_policy_advice_and_send_share_the_native_window(damage):
    conn = PolicyConn()
    conn.lua.execute(damage)
    state = GameState(conn)
    advice = asyncio.run(state.get_policies())
    assert advice.can_change_now is not True and not any(p.can_use_now for p in advice.available_policies)
    assert asyncio.run(state.set_policies(PLAN)).outcome["status"] == "not_submitted"
    assert not conn.unlocks and not conn.submissions


@pytest.mark.parametrize("damage", [
    "turn=turn+1", "busy=true", "Game.GetWinningTeam=function()return 1 end",
    "culture.GetCurrentGovernment=function()return 2 end",
    "slots[1]=-1", "slotTypes[0]=20", "numSlots=3",
    "unlockCost=240", "goldBalance=20", "locked[2]=true",
])
def test_reprice_and_recheck_before_the_first_debit(damage):
    conn = PolicyConn()
    conn.lua.execute("""
local read=Players[0].GetTreasury
Players[0].GetTreasury=function()
 local old=read():GetGoldBalance()
 return {GetGoldBalance=function()
  """ + damage + """
  return old
 end}
end
""")
    outcome = asyncio.run(GameState(conn).set_policies(PLAN))
    assert not conn.unlocks and not conn.submissions, outcome
    assert outcome.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("damage", [
    "GameInfo.Policies.POLICY_CIVIL_PRESTIGE=GameInfo.Policies[4]",
    "GameInfo.Policies[2].Hash=104",
    "slots[2]=4",
])
def test_corrupt_policy_identity_cannot_replace_a_different_card(damage):
    conn = PolicyConn()
    conn.lua.execute(damage)
    outcome = asyncio.run(GameState(conn).set_policies(PLAN))
    assert not conn.unlocks and not conn.submissions, outcome
    assert outcome.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("damage", [
    "Game.GetWinningTeam=function()return 1 end", "GameConfiguration.IsPaused=function()return true end",
    "GameInfo.Policies[2].Hash=104",
    "__civmcpPolicyPlan.add[2]=104", "__civmcpPolicyPlan.clear[1]=3",
    "goldBalance=900", "PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_OTHER' end",
])
def test_changed_paid_plan_is_not_sent_or_charged_twice(damage):
    conn = PolicyConn()
    native = conn.execute_write
    async def between_stages(code):
        if "POLICY_CONTINUED|" in code:
            conn.lua.execute(damage)
        return await native(code)
    conn.execute_write = between_stages
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert len(conn.unlocks)==1 and not conn.submissions


@pytest.mark.parametrize("stage", ["unlock", "policy"])
def test_explicit_native_denial_does_not_advance_a_policy_stage(stage):
    conn = PolicyConn()
    fn = "UI.RequestPlayerOperation" if stage == "unlock" else "culture.RequestPolicyChanges"
    conn.lua.execute(f"local native={fn};{fn}=function(...) native(...);return false end")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert len(conn.unlocks) == 1 and len(conn.submissions) == int(stage == "policy")


@pytest.mark.parametrize("stage,damage", [
    ("READY", "conflict"), ("READY", "missing"), ("CONFIRMED", "conflict"),
    ("CONFIRMED", "missing"), ("CONFIRMED", "noop"),
])
def test_contradictory_policy_receipts_do_not_release_the_pending_gate(stage, damage):
    conn = PolicyConn()
    native = conn.execute_write
    async def altered(code):
        rows = await native(code)
        record = next((r for r in rows if r.startswith("POLICY_"+stage+"|")), None)
        if record:
            if damage=="missing":
                return [r for r in rows if not r.startswith("POLICY_PROGRESS|")]
            if damage=="noop":
                rows[rows.index(record)] = record.replace("|SET", "|UNCHANGED")
            else:
                rows.append("POLICY_OBSERVED|"+record.split("|")[1]+"|POLICY_LAYOUT_CHANGED")
        return rows
    conn.execute_write = altered
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert len(conn.unlocks) == 1 and len(conn.submissions) == int(stage == "CONFIRMED")
    assert state.pending_action_blocks_mutations


def test_ready_receipt_starts_next_policy_stage_without_polling_it_again():
    conn = PolicyConn()
    native = conn.execute_write
    ready_reads = 0

    async def limited(code):
        nonlocal ready_reads
        rows = await native(code)
        if any(line.startswith("POLICY_READY|") for line in rows):
            ready_reads += 1
            if ready_reads > 1:
                # A repeated poll here can outrun the transport deadline.
                await asyncio.sleep(1)
        return rows

    conn.execute_write = limited
    result = asyncio.run(GameState(conn).set_policies(PLAN))
    assert result.startswith("POLICIES_SET|"), result
    assert ready_reads == 1 and len(conn.unlocks) == len(conn.submissions) == 1


def test_blocked_purchase_cannot_continue_policy_or_redirect_to_unit_list():
    conn = PolicyConn()
    conn.lose_after = "unlock"
    game = GameState(conn)
    ctx = make_ctx(game=game)
    plan = "2=POLICY_CIVIL_PRESTIGE 0=POLICY_DISCIPLINE"
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.set_policies(ctx, plan))
    blocked = asyncio.run(server.purchase_tile(ctx, 65537, 11, 10))
    data = blocked.outcome["data"]
    assert not data["submitted"] and data["blocked_by"] == "action"
    assert data["next_command"] == "policy set 0=POLICY_DISCIPLINE 2=POLICY_CIVIL_PRESTIGE"
    assert data["pending_request"]["next_command"] == data["next_command"]
    assert len(conn.unlocks) == 1 and not conn.submissions
    assert asyncio.run(server.set_policies(ctx, plan)).startswith("POLICIES_SET|")
    assert len(conn.unlocks) == len(conn.submissions) == 1


@pytest.mark.parametrize("setup", [
    "slots[2]=999",
    "GameInfo.Policies.POLICY_CIVIL_PRESTIGE=GameInfo.Policies[1]",
    "GameInfo.Policies[2].Index=-1;slots[2]=-1",
])
def test_policy_baseline_and_requested_identity_must_exist_before_noop_or_debit(setup):
    conn = PolicyConn()
    conn.lua.execute(setup)
    result = asyncio.run(GameState(conn).set_policies(PLAN))
    assert not conn.unlocks and not conn.submissions, result
    assert result.outcome["status"] == "not_submitted", result


@pytest.mark.parametrize("alter", [
    # Put the previous card back with internally consistent IDs and hashes.
    "r.final[2]=1;r.requested[2]='POLICY_NATURAL_PHILOSOPHY';r.add[2]=101",
    # Alter an omitted slot and keep all requests intact.
    "r.final[3]=6;r.add[3]=106",
    # Make the tampered price and account still add up.
    "r.cost=40;r.balance=900",
])
def test_paid_policy_continuation_remembers_the_original_request_and_untouched_slots(alter):
    conn = PolicyConn()
    native = conn.execute_write

    async def redirect(code):
        if "POLICY_CONTINUED|" in code:
            conn.lua.execute("local r=__civmcpPolicyPlan;" + alter)
        return await native(code)

    conn.execute_write = redirect
    state = GameState(conn)
    for _ in range(2):
        result = asyncio.run(state.set_policies(PLAN))
        assert len(conn.unlocks) == 1 and not conn.submissions, result
        assert "OUTCOME_UNKNOWN" in result and state.pending_action_blocks_mutations
    assert conn.lua.eval("goldBalance") == 860


@pytest.mark.parametrize("alter", [
    "ignoreSubmission=true;callback=function()__civmcpPolicyPlan.final[2]=1 end",
    "callback=function()local r=__civmcpPolicyPlan;r.unlockEntered=nil;r.unlockReturned=nil end",
    "callback=function()GameInfo.Policies[2].PolicyType='POLICY_WRONG' end",
])
def test_policy_confirmation_does_not_accept_a_rewritten_target_or_payment_stage(alter):
    conn = PolicyConn()
    conn.lua.execute(alter + """
local apply=culture.RequestPolicyChanges
culture.RequestPolicyChanges=function(...)apply(...);callback()end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert len(conn.unlocks) == len(conn.submissions) == 1
    assert state.pending_action_blocks_mutations


def test_policy_confirmation_rechecks_an_earlier_slot_after_reading_the_last_slot():
    conn = PolicyConn()
    conn.lua.execute("""
local get=culture.GetSlotPolicy
culture.GetSlotPolicy=function(self,slot)
 if slot==3 and policyMade then slots[0]=-1 end
 return get(self,slot)
end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert len(conn.unlocks) == len(conn.submissions) == 1
    assert state.pending_action_blocks_mutations


def test_valid_relocation_and_noop_have_one_total_payment_and_one_submission():
    conn = PolicyConn()
    state = GameState(conn)
    plan = {1: "POLICY_NATURAL_PHILOSOPHY", 2: "POLICY_CIVIL_PRESTIGE", 3: "POLICY_URBAN_PLANNING"}
    assert asyncio.run(state.set_policies(plan)).startswith("POLICIES_SET|")
    assert conn.current_slots() == {0: 3, 1: 1, 2: 2, 3: 4}
    assert asyncio.run(state.set_policies(plan)).startswith("POLICIES_UNCHANGED|")
    assert len(conn.unlocks) == len(conn.submissions) == 1


@pytest.mark.parametrize("change", [
    "r.noop=true; r.final=r.current; r.unlockEntered=nil; r.unlockReturned=nil",
    "r.count=3; r.types[3]=nil; r.current[3]=nil; r.final[3]=nil; r.clear[4]=nil; r.add[3]=nil; numSlots=3",
    "r.final[10]=r.final[2]",
    "GameInfo.Policies[3].GovernmentSlotType='SLOT_ECONOMIC'",
    "GameInfo.GovernmentSlots[10].GovernmentSlotType='SLOT_DIPLOMATIC'",
])
def test_unlock_cannot_change_mode_shape_or_card_metadata(change):
    conn = PolicyConn()
    conn.lua.execute("""
local operation=UI.RequestPlayerOperation
UI.RequestPlayerOperation=function(...)
 operation(...)
 local r=__civmcpPolicyPlan
 """ + change + """
end
""")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
        assert state.pending_action_blocks_mutations
        assert len(conn.unlocks) == 1 and not conn.submissions


def test_uncertain_submission_cannot_roll_back_to_ready_and_submit_twice():
    conn = PolicyConn()
    conn.lua.execute("ignoreSubmission=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    conn.lua.execute("local r=__civmcpPolicyPlan;r.policyEntered=nil;r.policyReturned=nil")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert state.pending_action_blocks_mutations
    assert len(conn.unlocks) == len(conn.submissions) == 1


def test_paid_receipt_cannot_be_relabelled_as_free_even_with_consistent_flags():
    conn = PolicyConn()
    native = conn.execute_write

    async def alter(code):
        rows = await native(code)
        if any(line.startswith("POLICY_CONFIRMED|") for line in rows):
            return [line.replace("unlock_entered:true|unlock_returned:true", "unlock_entered:false|unlock_returned:false")
                    for line in rows]
        return rows

    conn.execute_write = alter
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert state.pending_action_blocks_mutations
    conn.execute_write = native
    assert asyncio.run(state.set_policies(PLAN)).startswith("POLICIES_SET|")
    assert len(conn.unlocks) == len(conn.submissions) == 1


@pytest.mark.parametrize("stage", ["unlock", "policy"])
def test_lost_ack_recovery_uses_only_the_original_policy_request(stage):
    conn = PolicyConn()
    conn.lose_after = stage
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_policies(PLAN))
    assert state.pending_action_blocks_mutations
    assert asyncio.run(state.set_policies(PLAN)).startswith("POLICIES_SET|")
    assert not state.pending_action_blocks_mutations
    assert len(conn.unlocks) == len(conn.submissions) == 1
    assert conn.current_slots() == {0: 3, 1: 4, 2: 2, 3: 5}
