"""Public relationship calls retain original native requests across uncertainty."""
from civ_api import patch_runtime
import asyncio
import pytest
from test_friendship_confirmation_lua import FriendshipConn
from civ_api import GameState

class RelationshipConn(FriendshipConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''seed=123; turn=78
Game.GetCurrentGameTurn=function() return turn end
GameConfiguration={GetValue=function() return seed end, IsPaused=function() return false end}
PlayerConfigurations[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}
UI={IsGameCoreBusy=function() return false end}
''')

@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT",0.01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL",0.001)

class WarConn(RelationshipConn):
    def __init__(self, peace=False):
        super().__init__()
        self.lua.globals().initial_war=peace
        self.lua.execute('''
war_reads=0; war_steps={{[0]=initial_war,[1]=initial_war}}; war_submitted=false
for owner=0,1 do
 local who=owner
 local d={HasMet=function() return true end,CanDeclareWarOn=function() return true end,
          IsDiplomaticActionValid=function() return true end,
          CanMakePeaceWith=function() return true end}
 d.IsAtWarWith=function(_,target)
  assert(target==1-who)
  if not war_submitted then return initial_war end
  if who==0 then war_reads=war_reads+1 end
  return war_steps[math.max(1,math.min(war_reads,#war_steps))][who]
 end
 Players[owner].GetDiplomacy=function() return d end
end
local request=DiplomacyManager.RequestSession
DiplomacyManager.RequestSession=function(...) request(...);war_submitted=true end
DealProposalAction.PROPOSED=3
''')

@pytest.mark.parametrize('action',['MAKE_PEACE','DECLARE_SURPRISE_WAR','DECLARE_FORMAL_WAR','DECLARE_HOLY_WAR','DECLARE_LIBERATION_WAR','DECLARE_RECONQUEST_WAR','DECLARE_PROTECTORATE_WAR','DECLARE_COLONIAL_WAR','DECLARE_TERRITORIAL_WAR'])
def test_war_and_peace_require_bilateral_change_and_repeat_only_reads(action):
    async def scenario():
        conn=WarConn(action=='MAKE_PEACE');gs=GameState(conn)
        async def call():
            return await gs.propose_peace(1) if action=='MAKE_PEACE' else await gs.send_diplomatic_action(1,action)
        assert 'OUTCOME_UNKNOWN' in await call()
        count=len(conn.lua.globals().mutations)
        assert 'OUTCOME_UNKNOWN' in await call()
        assert len(conn.lua.globals().friendship_requests)==1
        assert len(conn.lua.globals().mutations)==count
        final='false' if action=='MAKE_PEACE' else 'true'
        conn.lua.execute(f'war_steps={{{{[0]={final},[1]={final}}}}}')
        assert (await call()).startswith('ACCEPTED|')
        assert len(conn.lua.globals().friendship_requests)==1
        assert len(asyncio.all_tasks())==1  # No delayed task can close a later session.
    asyncio.run(scenario())

def test_denounce_requires_our_new_denouncement_not_their_denouncement():
    async def scenario():
        conn=RelationshipConn();gs=GameState(conn)
        conn.lua.execute('''
denounce_turn=-1
Players[0]:GetDiplomacy().GetDenounceTurn=function() return denounce_turn end
DiplomaticStates.DENOUNCED=7010
GameInfo.DiplomaticStates[95]={Hash=7010,StateType="DIPLO_STATE_DENOUNCED"}
readbacks={{[0]=95,[1]=95}}
''')
        assert 'OUTCOME_UNKNOWN' in await gs.send_diplomatic_action(1,'DENOUNCE')
        conn.lua.execute('denounce_turn=78')
        assert await gs.send_diplomatic_action(1,'DENOUNCE')=='ACCEPTED|Denounced Sweden'
        assert len(conn.lua.globals().friendship_requests)==1
    asyncio.run(scenario())

@pytest.mark.parametrize('action',['MAKE_PEACE','DECLARE_SURPRISE_WAR','ALLIANCE_RESEARCH','DENOUNCE'])
def test_existing_exact_relation_is_noop(action):
    if action=='ALLIANCE_RESEARCH':
        from test_alliance_confirmation_lua import AllianceConn
        conn=AllianceConn();conn.lua.execute('pre_state=44')
    elif action=='DENOUNCE':
        conn=RelationshipConn();conn.lua.execute('''
Players[0]:GetDiplomacy().GetDenounceTurn=function() return 78 end
DiplomaticStates.DENOUNCED=7010
GameInfo.DiplomaticStates[95]={Hash=7010,StateType="DIPLO_STATE_DENOUNCED"}
friendship_baseline=95;readbacks={{[0]=95,[1]=95}}
''')
    else:conn=WarConn(action!='MAKE_PEACE')
    gs=GameState(conn)
    call=gs.propose_peace(1) if action=='MAKE_PEACE' else gs.form_alliance(1,'RESEARCH') if action.startswith('ALLIANCE_') else gs.send_diplomatic_action(1,action)
    result = asyncio.run(call)
    assert result.startswith('ACCEPTED|')
    assert len(conn.lua.globals().friendship_requests)==0
    assert result.outcome["data"]["submitted"] is False
    assert "No new request submitted" in result
    assert list(conn.lua.globals().mutations.values())==[]

@pytest.mark.parametrize('phase',['AddResponse','CloseSession'])
def test_native_interruption_after_relationship_effect_still_requires_returned_protocol(phase):
    async def scenario():
        conn=RelationshipConn();gs=GameState(conn)
        conn.lua.execute(f'''local original=DiplomacyManager.{phase}
DiplomacyManager.{phase}=function(...)
 original(...);readbacks={{{{[0]=87,[1]=87}}}};error("native interrupted after effect")
end''')
        assert 'OUTCOME_UNKNOWN' in await gs.send_diplomatic_action(1,'DECLARE_FRIENDSHIP')
        assert 'OUTCOME_UNKNOWN' in await gs.send_diplomatic_action(1,'DECLARE_FRIENDSHIP')
        assert len(conn.lua.globals().friendship_requests)==1
    asyncio.run(scenario())


def test_pending_friendship_points_to_popup_check_then_the_retained_request(quick):
    conn = RelationshipConn()
    state = GameState(conn)
    result = asyncio.run(state.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert "OUTCOME_UNKNOWN" in result
    pending = state.pending_recovery_facts["action"]
    assert pending["next_command"] == "diplomacy action 1 DECLARE_FRIENDSHIP"
    assert "turn status" in result
    conn.lua.execute("readbacks={{[0]=87,[1]=87}}")
    confirmed = asyncio.run(state.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert confirmed.startswith("ACCEPTED|")
    assert confirmed.outcome["data"]["request_id"] == pending["request_id"]
    assert conn.lua.eval("#friendship_requests") == 1


@pytest.mark.parametrize("eligibility", ["false", "0", "'true'", "nil", "error('unknown')"])
def test_general_war_permission_is_not_permission_for_a_specific_declaration(eligibility):
    conn = WarConn()
    conn.lua.execute(f"""
    Players[0]:GetDiplomacy().IsDiplomaticActionValid=function(_,key,target,details)
     if key=='DIPLOACTION_DECLARE_FORMAL_WAR' and target==1 and details==true then return {eligibility} end
     return true
    end
    """)
    state = GameState(conn)
    result = asyncio.run(state.send_diplomatic_action(1, "DECLARE_FORMAL_WAR"))
    assert "CANNOT_DECLARE_WAR" in result
    assert not conn.lua.eval("war_submitted") and not state.pending_action_summary


@pytest.mark.parametrize("action", ["DECLARE_WAR", "Resident Embassy", "MAKE_ALLIANCE"])
def test_unsupported_relationship_is_a_local_refusal_with_no_request(action):
    conn = RelationshipConn()
    state = GameState(conn)
    result = asyncio.run(state.send_diplomatic_action(1, action))
    assert not list(conn.lua.globals().mutations.values()) and not state.pending_action_summary
    assert result.outcome["status"] == "not_submitted"
    assert result.outcome["code"] == "UNSUPPORTED_DIPLOMATIC_ACTION"
    assert result.outcome["data"]["submitted"] is False
    assert result.outcome["data"]["next_command"] == "diplomacy list"


@pytest.mark.parametrize("fault", ["conflicting", "blank", "truncated"])
def test_incomplete_relationship_reply_waits_for_an_unambiguous_read(fault):
    class Corrupt(RelationshipConn):
        inject = True

        async def execute_write(self, source):
            rows = await super().execute_write(source)
            match = next((r for r in rows if r.startswith("RELATIONSHIP_CONFIRMED|")), None)
            if match and self.inject:
                _, token, _ = match.split("|")
                if fault == "blank":
                    rows[rows.index(match)] = f"RELATIONSHIP_CONFIRMED|{token}|  "
                elif fault == "conflicting":
                    rows.append(f"RELATIONSHIP_OBSERVED|{token}|RELATIONSHIP_UNCONFIRMED")
                else:
                    rows.append("RELATIONSHIP_REJECTED")
            return rows

    conn = Corrupt()
    conn.lua.execute("readbacks={{[0]=87,[1]=87}}")
    game = GameState(conn)
    def action():
        return asyncio.run(game.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert "OUTCOME_UNKNOWN" in action() and game.pending_action_summary
    conn.inject = False
    assert action().startswith("ACCEPTED|")
    assert not game.pending_action_summary and conn.lua.eval("#friendship_requests") == 1


@pytest.mark.parametrize("met", ["false", "nil", "0"])
def test_unmet_contact_cannot_be_named_even_when_already_at_peace(met):
    conn = WarConn()
    conn.lua.execute(f"""
    Players[0]:GetDiplomacy().HasMet=function() return {met} end
    name_reads=0
    PlayerConfigurations[1].GetCivilizationShortDescription=function()name_reads=name_reads+1;return 'Sweden' end
    """)
    result = asyncio.run(GameState(conn).propose_peace(1))
    assert "NOT_MET" in result and "Sweden" not in result
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("name_reads==0 and #friendship_requests==0")


def test_peace_requires_a_real_player_and_verified_life_status():
    conn = WarConn()
    conn.lua.execute("Players[1].IsAlive=function()return 0 end")
    reply = asyncio.run(GameState(conn).propose_peace(1))
    assert "INVALID_PLAYER" in reply and not conn.lua.eval("#friendship_requests")


@pytest.mark.parametrize("player", [None, -1, True, 1.5, 63])
def test_invalid_relationship_player_is_rejected_before_world_queries(player):
    conn = RelationshipConn()
    result = asyncio.run(GameState(conn).propose_peace(player))
    assert result.outcome["status"] == "not_submitted" and not conn.calls


@pytest.mark.parametrize("effect", ["accepted", "rejected", "unchanged"])
def test_relationship_outcome_keeps_effect_separate_from_submission(effect):
    from test_relationship_refusal import RefusalConn
    conn = RefusalConn("RESIDENT_EMBASSY")
    if effect == "accepted":
        conn.lua.execute("refusal.StatementType='OTHER';charge_access=true;access_steps={true}")
    elif effect == "unchanged":
        conn.lua.execute("already=true")
    result = asyncio.run(GameState(conn).send_diplomatic_action(1, "RESIDENT_EMBASSY"))
    assert result.outcome["status"] == "confirmed"
    data = result.outcome["data"]
    assert data["submitted"] is (effect != "unchanged")
    assert data["relationship_result"] == effect and data["diplomatic_action"] == "RESIDENT_EMBASSY"


@pytest.mark.parametrize("change", [
    "sessions[1]=71;infos[71]={FromPlayer=1,ToPlayer=0}",
    "sessions[2]=71;infos[71]={FromPlayer=2,ToPlayer=0}",
    "DiplomacyManager.HasQueuedSession=function()return true end",
    "DiplomacyManager.HasQueuedSession=function()return nil end",
    "DealManager.HasPendingDeal=function()return true end",
    "Players[0]:GetDiplomacy().CanMakePeaceWith=function()return 0 end",
    "Players[0]:GetDiplomacy().CanMakePeaceWith=function()initial_war=false;return true end",
])
def test_peace_protects_other_sessions_and_pending_deals(change):
    conn = WarConn(True)
    conn.lua.execute(change)
    game = GameState(conn)
    result = asyncio.run(game.propose_peace(1))
    assert result.outcome["status"] == "not_submitted" and not game.pending_action_summary
    assert conn.lua.eval("#friendship_requests==0 and #mutations==0")


@pytest.mark.parametrize("change", [
    "seed=51", "turn=79", "Players[0].IsTurnActive=function()return false end",
    "GameConfiguration.IsPaused=function()return true end", "Game.GetWinningTeam=function()return 1 end",
    "UI.IsGameCoreBusy=function()return true end",
    "Players[1].IsAlive=function()return false end",
    "PlayerConfigurations[1].GetCivilizationTypeName=function()return 'CIVILIZATION_ROME' end",
    "Players[0]:GetDiplomacy().HasMet=function()return false end",
    "sessions[2]=71", "DiplomacyManager.HasQueuedSession=function()return true end",
])
def test_friendship_rechecks_participants_and_session_after_eligibility(change):
    conn = RelationshipConn()
    conn.lua.execute(f"Players[0]:GetDiplomacy().IsDiplomaticActionValid=function() {change};return true end")
    result = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert conn.lua.eval("#friendship_requests==0 and #mutations==0")
    assert result.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("change", [
    "access_cost=50", "gold=20", "already=true", "already=nil",
])
def test_embassy_rechecks_actual_price_balance_and_access_before_request(change):
    from test_access_confirmation_lua import AccessConn
    conn = AccessConn()
    conn.lua.execute(f"Players[0]:GetDiplomacy().IsDiplomaticActionValid=function() {change};return true end")
    result = asyncio.run(GameState(conn).send_diplomatic_action(1, "RESIDENT_EMBASSY"))
    assert conn.lua.eval("#friendship_requests==0 and #mutations==0")
    assert result.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("change", [
    "infos[sid].ToPlayer=2", "sessions[1]=81", "infos[sid]=nil", "turn=79",
])
def test_changed_dialogue_is_never_answered_or_closed_on_retry(change):
    conn = RelationshipConn()
    conn.lua.execute(f"""
    readbacks={{{{[0]=87,[1]=87}}}}
    DiplomacyManager.AddResponse=function(sid) table.insert(mutations,'response');{change} end
    """)
    game = GameState(conn)
    for _ in range(2):
        reply = asyncio.run(game.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
        assert "OUTCOME_UNKNOWN" in reply and game.pending_action_summary
        assert conn.lua.eval("#friendship_requests==1 and #mutations==1 and mutations[1]=='response'")


@pytest.mark.parametrize("change", [
    "r.steps.request.returned=false", "r.steps.response2=nil", "r.steps.close.entered=0",
    "r.sid=-1", "r.noop=true", "r.refused=0",
    "Players[1].IsAlive=function()return false end",
    "Players[0]:GetDiplomacy().HasMet=function()return false end",
    "PlayerConfigurations[1].GetCivilizationTypeName=function()return 'CIVILIZATION_ROME' end",
])
def test_matching_effect_cannot_override_inconsistent_relationship_receipt(change):
    conn = RelationshipConn()
    game = GameState(conn)
    def send():
        return asyncio.run(game.send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert "OUTCOME_UNKNOWN" in send()
    conn.lua.execute("readbacks={{[0]=87,[1]=87}};local r=__civmcpRelationship;" + change)
    assert "OUTCOME_UNKNOWN" in send() and game.pending_action_summary
    assert conn.lua.eval("#friendship_requests==1")


@pytest.mark.parametrize("change", ["sessions[1]=nil", "infos[80].ToPlayer=2", "infos[80]=nil"])
def test_alliance_must_bind_open_session_before_proposing_deal(change):
    from test_alliance_confirmation_lua import AllianceConn
    conn = AllianceConn()
    conn.lua.execute(f"""
    local request=DiplomacyManager.RequestSession
    DiplomacyManager.RequestSession=function(...) request(...);{change} end
    """)
    game = GameState(conn)
    for _ in range(2):
        result = asyncio.run(game.form_alliance(1, "RESEARCH"))
        assert "OUTCOME_UNKNOWN" in result and game.pending_action_summary
        assert conn.lua.eval("#friendship_requests==1 and #alliance_sends==0")


def test_unknown_negative_session_number_does_not_authorize_relationship():
    conn = RelationshipConn()
    conn.lua.execute("sessions[2]=-2")
    result = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert "DIPLOMACY_SESSION_UNKNOWN" in result
    assert conn.lua.eval("#friendship_requests==0")


@pytest.mark.parametrize("major", ["false", "nil", "0"])
def test_denounce_does_not_open_a_session_without_a_verified_major(major):
    conn = RelationshipConn()
    conn.lua.execute(f"""
    Players[1].IsMajor=function() return {major} end
    Players[0]:GetDiplomacy().GetDenounceTurn=function()return -1 end
    """)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DENOUNCE"))
    assert conn.lua.eval("#friendship_requests==0 and #mutations==0")
    assert reply.outcome["data"]["reason"] == "MAJOR_CIV_REQUIRED"


@pytest.mark.parametrize("change", [
    "Players[1].IsMajor=function() return false end",
    "valid=false",
    "sessions[2]=81",
])
def test_eligibility_cannot_expire_while_enumerating_other_sessions(change):
    conn = RelationshipConn()
    conn.lua.execute(f"""
    DiplomacyManager.HasQueuedSession=function() {change};return false end
    """)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert conn.lua.eval("#friendship_requests==0")
    assert reply.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("change", [
    "d.CanDeclareWarOn=function()return false end",
    "d.IsDiplomaticActionValid=function()return false end",
    "GameConfiguration.IsPaused=function()return true end",
])
def test_declaration_rechecks_permission_after_session_lookup(change):
    conn = WarConn()
    conn.lua.execute(f"""
    local d=Players[0]:GetDiplomacy()
    DiplomacyManager.HasQueuedSession=function() {change};return false end
    """)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FORMAL_WAR"))
    assert not conn.lua.eval("war_submitted")
    assert reply.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("change", [
    "__civmcpRelationship=nil", "turn=turn+1", "seed=56",
    "Players[1].IsAlive=function()return false end",
])
def test_last_busy_read_does_not_authorize_a_different_world_or_receipt(change):
    conn = RelationshipConn()
    conn.lua.execute(f"""
    local queued=false
    DiplomacyManager.HasQueuedSession=function() queued=true;return false end
    UI.IsGameCoreBusy=function() if queued then {change} end;return false end
    """)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FRIENDSHIP"))
    assert conn.lua.eval("#friendship_requests==0")
    assert reply.outcome["status"] == "not_submitted"


def test_war_declaration_reports_only_observed_changes_and_original_dialogue():
    conn = WarConn()
    conn.lua.execute("""
    war_steps={{[0]=true,[1]=true}}
    local d=Players[0]:GetDiplomacy()
    local orig=d.IsAtWarWith
    d.IsAtWarWith=function(self,id)
        if id==1 then return orig(self,id) end
        if id==4 then return true end
        return war_submitted
    end
    d.HasMet=function(_,id) return id~=5 and (id~=3 or war_submitted) end
    local function foreign(id)
        local obj={IsAlive=function()return true end,IsMajor=function()return id~=3 end}
        obj.GetDiplomacy=function()
            if id==5 then leaked=true end
            return {IsAtWarWith=function()return id==4 or war_submitted end}
        end
        return obj
    end
    for id=2,5 do Players[id]=foreign(id) end
    """)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FORMAL_WAR"))
    assert not conn.lua.eval("leaked")
    data = reply.outcome["data"]
    assert data["relationship_result"] == "war_declared"
    assert data["additional_war_opponents"] == [2]
    assert data["newly_met_war_opponents"] == [3]
    assert data["open_session_id"] == 80
    assert "diplomacy pending" in reply and "War declared on Sweden" in reply


def test_already_at_war_does_not_certify_a_specific_war_type():
    conn = WarConn(peace=True)
    reply = asyncio.run(GameState(conn).send_diplomatic_action(1, "DECLARE_FORMAL_WAR"))
    assert reply.outcome["data"]["submitted"] is False
    assert "already at war" in reply.lower() and "satisfies DECLARE_FORMAL_WAR" not in reply
