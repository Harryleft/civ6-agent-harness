"""Government and dedication choices through MCP/GameState and real Lua."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from test_unit_readiness import ReadyConn

GOV = 'GOVERNMENT_OLIGARCHY'


class ChoiceConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.cancel_reply = False
        self.lua.execute('''
government,anarchy,endTurn,anarchyTurns=0,false,-1,0
considered,considerationCalls=false,0
unlocked,eligible,made,civicCompleted,accepted=true,true,false,true,true
local row={Index=2,Hash=402,GovernmentType='GOVERNMENT_OLIGARCHY',Name='Oligarchy'}
GameInfo.Governments={[2]=row,[402]=row,GOVERNMENT_OLIGARCHY=row}
Players[0].IsTurnActive=function() return true end
Game.IsAllowStrategicCommands=function() return true end
function applyGovernment()
 made=true
 if anarchyTurns>0 then anarchy=true;government=-1;endTurn=turn+anarchyTurns
 else government=2 end
end
culture={
 GovernmentChangeConsidered=function() return considered end,
 SetGovernmentChangeConsidered=function(_,value)
  assert(value==true);considerationCalls=considerationCalls+1;considered=true
 end,
 GetCurrentGovernment=function() return government end,
 IsGovernmentUnlocked=function(_,hash) assert(hash==402,'unlocked needs Hash');return unlocked end,
 CanChangeGovernmentAtAll=function() return eligible end,
 GovernmentChangeMade=function() return made end,
 CivicCompletedThisTurn=function() return civicCompleted end,
 IsInAnarchy=function() return anarchy end,
 GetAnarchyEndTurn=function() return endTurn end,
 GetAnarchyTurns=function(_,index) assert(index==2,'anarchy duration needs Index');return anarchyTurns end,
 RequestChangeGovernment=function(_,hash)
  assert(hash==402,'government request needs Hash')
  table.insert(submissions,{kind='government',target=hash})
  if not deferred then applyGovernment() end
  if fail_request then error('native government request threw after entry') end
  return accepted
 end,
}
Players[0].GetCulture=function() return culture end
era,allowed,active,choices=2,3,{}, {7,8}
GameInfo.Eras={[2]={EraType='ERA_CLASSICAL'},[3]={EraType='ERA_MEDIEVAL'}}
GameInfo.CommemorationTypes={[7]={Index=7,CommemorationType='COMMEMORATION_SCIENCE'},[8]={Index=8,CommemorationType='COMMEMORATION_CULTURE'},[9]={Index=9,CommemorationType='COMMEMORATION_LOCKED'}}
eras={
 GetCurrentEra=function() return era end,
 GetPlayerNumAllowedCommemorations=function() return allowed end,
 GetPlayerActiveCommemorations=function() return active end,
 GetPlayerCommemorateChoices=function() return choices end,
}
Game.GetEras=function() return eras end
PlayerOperations={COMMEMORATE=5,PARAM_COMMEMORATION_TYPE='choice'}
function applyDedication(index) table.insert(active,index);allowed=allowed-1 end
UI.RequestPlayerOperation=function(owner,operation,params)
 assert(owner==0 and operation==5)
 table.insert(submissions,{kind='dedication',target=params.choice})
 if not deferred then applyDedication(params.choice) end
 if fail_request then error('native dedication operation threw after entry') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        ack_before = self.lua.eval('considerationCalls')
        rows = await super().execute_write(code)
        if self.lua.eval('#submissions') > before or self.lua.eval('considerationCalls') > ack_before:
            if self.cancel_reply:
                raise asyncio.CancelledError()
            if self.lose_reply:
                self.lose_reply = False
                raise OSError('native player choice ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('acknowledge',[
    'considerationCalls=considerationCalls+1',
    'considerationCalls=considerationCalls+1;error("acknowledgment failed")',
    'considerationCalls=considerationCalls+1;considered=true;error("failed after acknowledgment")',
])
@pytest.mark.parametrize('already_selected',[False,True])
def test_failed_consideration_keeps_government_facts_but_never_replays(acknowledge,already_selected):
    conn=ChoiceConn();state=GameState(conn)
    if already_selected: conn.lua.execute('government=2')
    conn.lua.execute('culture.SetGovernmentChangeConsidered=function() '+acknowledge+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.change_government(GOV))
    again=asyncio.run(state.change_government(GOV))
    assert 'OUTCOME_UNKNOWN' in again and 'CONSIDERATION_' in again
    assert conn.lua.eval('government')==2
    assert conn.lua.eval('considerationCalls')==1
    assert conn.lua.eval('#submissions')==(0 if already_selected else 1)


def test_anarchy_start_is_distinct_from_effective_government_and_does_not_block_turns():
    conn = ChoiceConn(); state = GameState(conn); ctx = make_ctx(game=state)
    conn.lua.execute('anarchyTurns=3')
    result = asyncio.run(server.change_government(ctx,GOV))
    assert result.startswith('GOVERNMENT_CHANGE_STARTED|'), result
    assert 'target:GOVERNMENT_OLIGARCHY' in result and 'anarchy_until:44' in result
    assert result.outcome["status"] == "started"
    assert state.last_action_confirmation["status"] == "started"
    facts = result.outcome["data"]
    assert facts["submitted"] is True and facts["target"] == GOV
    assert facts["anarchy_until"] == 44 and facts["remaining"] == 3
    assert conn.lua.eval('government') == -1
    assert state.pending_action_summary is None
    assert not state.pending_action_blocks_mutations
    assert conn.lua.eval('#submissions') == 1
    assert asyncio.run(state.skip_unit(196608)).startswith('SKIPPED')
    assert conn.lua.eval('#submissions') == 2


def test_heroic_choices_consume_one_choice_each_and_repeating_active_choice_is_noop():
    conn = ChoiceConn(); state = GameState(conn); ctx = make_ctx(game=state)
    assert asyncio.run(server.choose_dedication(ctx,7)).startswith('DEDICATION_CHOSEN|')
    result = asyncio.run(server.choose_dedication(ctx,7))
    assert result.startswith('DEDICATION_UNCHANGED|')
    assert result.outcome["data"]["submitted"] is False
    assert asyncio.run(server.choose_dedication(ctx,8)).startswith('DEDICATION_CHOSEN|')
    assert conn.lua.eval('#submissions') == 2
    assert conn.lua.eval('allowed') == 1
    conn.lua.execute('allowed=0;choices=nil')
    assert asyncio.run(server.choose_dedication(ctx,7)).startswith('DEDICATION_UNCHANGED|')
    assert conn.lua.eval('#submissions') == 2


@pytest.mark.parametrize('operation,target,read_patch,restore,label', [
    ('change_government', GOV,
     'culture.GetCurrentGovernment=function() error("read unavailable") end',
     'culture.GetCurrentGovernment=function() return government end;applyGovernment()', 'GOVERNMENT_CHANGED'),
    ('choose_dedication', 7,
     'eras.GetPlayerActiveCommemorations=function() error("read unavailable") end',
     'eras.GetPlayerActiveCommemorations=function() return active end;applyDedication(7)', 'DEDICATION_CHOSEN'),
])
def test_choice_readback_error_preserves_original_intent_until_readable(operation,target,read_patch,restore,label):
    conn = ChoiceConn(); state = GameState(conn)
    conn.lua.execute('deferred=true')
    call = getattr(state, operation)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(call(target))
    conn.lua.execute(read_patch)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(call(target))
    conn.lua.execute(restore)
    assert asyncio.run(call(target)).startswith(label + '|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("damage", [
    lambda row: row.replace("DEDICATION_CHOSEN", "RESEARCHING"),
    lambda row: row.replace("DEDICATION_CHOSEN", "DEDICATION_UNCHANGED"),
    lambda row: row.replace("COMMEMORATION_SCIENCE", "COMMEMORATION_CULTURE"),
    lambda row: row + "\nCHOICE_OBSERVED|pending|DEDICATION_UNCONFIRMED",
])
def test_damaged_choice_receipt_needs_readback_without_second_submission(damage):
    class Damaged(ChoiceConn):
        corrupt = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            return [line for r in rows for line in (
                damage(r).splitlines() if self.corrupt and r.startswith('CHOICE_CONFIRMED|') else [r])]

    conn = Damaged()
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_dedication(7))
    conn.corrupt = False
    assert asyncio.run(state.choose_dedication(7)) == 'DEDICATION_CHOSEN|COMMEMORATION_SCIENCE'
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("state_change", [
    "active={7}", "active={7};allowed=1", "active={7,7};allowed=2",
    "active={7};allowed=2;GameInfo.CommemorationTypes[7].CommemorationType='OTHER'",
    "active={7};allowed=2;__civmcpPlayerChoice.noop='false'",
    "active={7};allowed=2;__civmcpPlayerChoice.owner=1",
])
def test_dedication_confirmation_needs_exactly_one_slot_and_original_identity(state_change):
    conn = ChoiceConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.choose_dedication(7))
    conn.lua.execute(state_change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.choose_dedication(7))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("mutation", [
    "choices={[1]=7,[3]=8}", "choices={7,7}", "active={[2]=7}", "choices={7,'invalid'}",
])
def test_malformed_native_choice_lists_never_submit(mutation):
    conn = ChoiceConn()
    conn.lua.execute(mutation)
    assert 'CHOICE_REFUSED' in asyncio.run(GameState(conn).choose_dedication(7))
    assert conn.lua.eval('#submissions') == 0


def age_conn():
    conn = ChoiceConn()
    conn.lua.execute("""
Locale={Lookup=function(v) return v end}
GameInfo.Eras[2].Name="Classical"
eras.HasHeroicGoldenAge=function() return true end
eras.HasGoldenAge=function() return true end
eras.HasDarkAge=function() return false end
eras.GetPlayerCurrentScore=function() return 21 end
eras.GetPlayerDarkAgeThreshold=function() return 28 end
eras.GetPlayerGoldenAgeThreshold=function() return 39 end
GameInfo.CommemorationTypes[8].NormalAgeBonusDescription='normal|continued'
GameInfo.CommemorationTypes[8].GoldenAgeBonusDescription='gold|heroic'
allowed=1
""")
    return conn


def test_heroic_picker_masks_already_active_choices_and_preserves_localized_text():
    conn = age_conn()
    conn.lua.execute("active={7}")
    status = asyncio.run(GameState(conn).get_dedications())
    assert [c.index for c in status.choices] == [8]
    assert status.choices[0].golden_desc == 'gold|heroic'
    conn.lua.execute('active={7,8};allowed=0')
    assert asyncio.run(GameState(conn).get_dedications()).choices == []


@pytest.mark.parametrize("setup", [
    "active={[2]=8}", "active={7,7}", "active={7,8}",
    "choices={[1]=7,[3]=8}", "choices={7,88}",
    "GameInfo.CommemorationTypes[8].Index=10",
    "eras.GetPlayerDarkAgeThreshold=function() return nil end",
    "eras.HasHeroicGoldenAge=function() return nil end",
])
def test_unavailable_age_or_incomplete_dedications_cannot_be_presented_as_complete(setup):
    from civ_api import LuaError
    conn = age_conn()
    conn.lua.execute(setup)
    with pytest.raises((LuaError, ValueError)):
        asyncio.run(GameState(conn).get_dedications())

@pytest.mark.parametrize("initial", [0, 2])
def test_government_confirmed_requires_effective_target(initial):
    conn = ChoiceConn()
    conn.lua.globals().government = initial
    result = asyncio.run(GameState(conn).change_government(GOV))
    assert result.outcome["status"] == "confirmed"
    assert result.outcome["data"]["target"] == GOV
    assert result.outcome["data"]["submitted"] is True
    assert conn.lua.eval("government == 2 and not anarchy and considered")


@pytest.mark.parametrize("mode", ["immediate", "repeat", "query"])
def test_government_started_survives_delivery_and_lost_reply(tmp_path, mode):
    from contextlib import closing
    from types import SimpleNamespace
    from civ_api import RuntimeJournal, devtools_debug as debug

    conn = ChoiceConn()
    state = GameState(conn)
    conn.lua.execute("anarchyTurns=3")
    conn.lua.globals().deferred = mode != "immediate"
    tool = server.mcp._tool_manager.get_tool("change_government")
    args = {"government_type": GOV}
    token = "a" * 32
    with closing(RuntimeJournal(tmp_path)) as journal:
        ctx = make_ctx(game=state, journal=journal)
        ctx.request_context.meta = SimpleNamespace(**{"civ6/requestId": token})
        reply = asyncio.run(tool.run(args, context=ctx))
        if mode != "immediate":
            assert reply.structuredContent["outcome"]["status"] == "unknown"
            conn.lua.execute("applyGovernment()")
            if mode == "repeat":
                token = "b" * 32
                setattr(ctx.request_context.meta, "civ6/requestId", token)
                reply = asyncio.run(tool.run(args, context=ctx))
            else:
                reply = asyncio.run(server.mcp._tool_manager.get_tool("get_units").run({}, context=ctx))
        receipt = journal.delivery()
        assert receipt["outcome"] == reply.structuredContent["outcome"]
        phase = receipt["outcome"]
        if mode == "query":
            phase = phase["data"]["action_confirmation"]
            assert debug._matches_action_confirmation(phase, receipt["requests"][0]["action_request_id"])
        assert phase["status"] == "started" and phase["data"]["target"] == GOV
        assert conn.lua.eval("#submissions == 1 and government == -1")
        unknown = {"client_request_id": token, "arguments": args, "tool": "change_government"}
        session = ctx.request_context.lifespan_context.session_id
        assert debug._matches_write_delivery(receipt, unknown, session, tool.parameters)
        phase["data"]["target"] = "GOVERNMENT_WRONG"
        assert not debug._matches_write_delivery(receipt, unknown, session, tool.parameters)
        assert journal.acknowledge(receipt["journal_id"]) and not journal.requests()


@pytest.mark.parametrize("damage", ["GovernmentType='OTHER'", "Index=-1", "Hash=403"])
def test_government_mapping_change_cannot_certify_original_action(damage):
    conn = ChoiceConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.change_government(GOV))
    conn.lua.execute("applyGovernment();GameInfo.Governments[2]." + damage)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.change_government(GOV))
    assert conn.lua.eval("#submissions") == 1


def test_non_ascii_government_cannot_change_a_different_literal_id():
    conn = ChoiceConn()
    env = conn.lua.globals()
    target = "GOVERNMENT_政"
    row = env.GameInfo.Governments[2]
    # In Lua 5.1 a JSON Unicode escape can become plain text beginning with u.
    alias = "GOVERNMENT_u653f"
    env.GameInfo.Governments[alias] = row
    row.GovernmentType = alias
    result = asyncio.run(GameState(conn).change_government(target))
    assert len(env.submissions) == 0 and "CHOICE_REFUSED" in result
    row.GovernmentType = target
    env.GameInfo.Governments[target] = row
    assert asyncio.run(GameState(conn).change_government(target)) == "GOVERNMENT_CHANGED|" + target
    assert len(env.submissions) == 1


@pytest.mark.parametrize("target", ["GOVERNMENT_X|Y", "GOVERNMENT_X\nY", "GOVERNMENT_X\x00Y"])
def test_government_unrepresentable_receipt_is_refused_before_submission(target):
    conn = ChoiceConn()
    env = conn.lua.globals()
    row = env.GameInfo.Governments[2]
    row.GovernmentType = target
    env.GameInfo.Governments[target] = row
    result = asyncio.run(GameState(conn).change_government(target))
    assert result.outcome["data"]["submitted"] is False and len(env.submissions) == 0


def test_dedication_index_must_survive_lua_numeric_conversion():
    conn = ChoiceConn()
    # 2**53 + 1 rounds to 2**53 in the native Lua number type.
    conn.lua.execute("""
local alias=9007199254740992
choices={alias}
GameInfo.CommemorationTypes[alias]={Index=alias,CommemorationType='COMMEMORATION_OTHER'}
""")
    result = asyncio.run(GameState(conn).choose_dedication(2**53 + 1))
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("inside", [
    "turn=turn+1", "seed=seed+1", "Game.GetLocalPlayer=function() return 1 end",
    "PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_OTHER' end",
])
def test_government_read_must_not_cross_request_scope(inside):
    conn = ChoiceConn()
    state = GameState(conn)
    conn.lua.execute("""
    local original = culture.GetCurrentGovernment
    culture.GetCurrentGovernment = function()
     if considered then %s end
     return original()
    end
    """ % inside)
    result = asyncio.run(state.change_government(GOV))
    assert "OUTCOME_UNKNOWN" in result and state.pending_action_blocks_mutations
    assert conn.lua.eval("#submissions==1 and considerationCalls==1")


def test_government_missing_final_scope_is_retryable_but_known_conflict_is_sticky():
    class Withheld(ChoiceConn):
        mode = "missing"

        async def execute_write(self, code):
            lines = await super().execute_write(code)
            if self.mode == "missing":
                return [v for v in lines if not v.startswith("CHOICE_IDENTITY|")]
            if self.mode == "conflict":
                return [v.replace("719665280", "719665281") if v.startswith("CHOICE_IDENTITY|") else v for v in lines]
            return lines

    for mode in ("missing", "conflict"):
        conn = Withheld()
        conn.mode = mode
        state = GameState(conn)
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.change_government(GOV))
        conn.mode = "restored"
        repeated = asyncio.run(state.change_government(GOV))
        if mode == "conflict":
            assert "OUTCOME_UNKNOWN" in repeated and state.pending_action_blocks_mutations
        else:
            assert repeated.outcome["status"] == "confirmed"
        assert conn.lua.eval("#submissions==1 and considerationCalls==1")


def test_government_interval_uses_exact_decimal_and_rejects_inexact_sum():
    conn = ChoiceConn()
    conn.lua.execute("anarchyTurns=100000000000000")
    result = asyncio.run(GameState(conn).change_government(GOV))
    assert result.outcome["status"] == "started"
    assert result.outcome["data"]["anarchy_until"] == 100000000000041
    assert result.outcome["data"]["remaining"] == 100000000000000

    conn = ChoiceConn()
    conn.lua.execute("anarchyTurns=9007199254740991")
    result = asyncio.run(GameState(conn).change_government(GOV))
    assert "CHOICE_REFUSED" in result
    assert conn.lua.eval("#submissions==0 and considerationCalls==0")


@pytest.mark.parametrize("initial", [0, 2])
def test_changed_world_during_government_preflight_sends_nothing(initial):
    conn = ChoiceConn()
    conn.lua.globals().government = initial
    conn.lua.execute("Game.IsAllowStrategicCommands=function() seed=seed+1; return true end")
    state = GameState(conn)
    result = asyncio.run(state.change_government(GOV))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions==0 and considerationCalls==0")
    assert not state.pending_action_blocks_mutations
