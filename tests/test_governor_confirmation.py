"""Governor operations through MCP/GameState, real Lua and native-only adapters."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from test_unit_readiness import ReadyConn

GOV = 'GOVERNOR_THE_EDUCATOR'
PROMO = 'GOVERNOR_EDUCATOR_LIBRARIAN'


class GovernorConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.cancel_reply = False
        self.lua.execute('''
points,spent,eligible=4,0,true
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
governors,cities={},{}
function database(list,key)
 local lookup={}
 for _,row in ipairs(list) do lookup[row[key]]=row;lookup[row.Index]=row;lookup[row.Hash]=row end
 return setmetatable(lookup,{__call=function()
  local i=0;return function() i=i+1;return list[i] end
 end})
end
GameInfo.Governors=database({
 {GovernorType='GOVERNOR_THE_EDUCATOR',Index=1,Hash=101,Name='Pingala',Title='Educator',TransitionStrength=1},
 {GovernorType='GOVERNOR_THE_DEFENDER',Index=2,Hash=102,Name='Victor',Title='Defender',TransitionStrength=1},
},'GovernorType')
GameInfo.GovernorPromotions=database({
 {GovernorPromotionType='GOVERNOR_EDUCATOR_LIBRARIAN',Index=11,Hash=211,Name='Librarian',Description='Science',Level=0},
 {GovernorPromotionType='GOVERNOR_EDUCATOR_RESEARCHER',Index=12,Hash=212,Name='Researcher',Description='More science',Level=1},
},'GovernorPromotionType')
GameInfo.GovernorPromotionSets=function()
 local i=10
 return function() i=i+1;if i<=12 then return {GovernorType='GOVERNOR_THE_EDUCATOR',GovernorPromotion=GameInfo.GovernorPromotions[i].GovernorPromotionType} end end
end
Locale={Lookup=function(value) return value end}
for _,id in ipairs({65537,65538}) do
 local city={id=id,owner=0,x=id%65536,y=8}
 city.GetID=function(self) return self.id end
 city.GetOwner=function(self) return self.owner end
 city.GetX=function(self) return self.x end
 city.GetY=function(self) return self.y end
 city.GetName=function() return 'Uruk' end
 cities[id]=city
end
CityManager={GetCity=function(owner,id) for _,city in pairs(cities) do if city.id%65536==id then return city end end end}
function addGovernor(hash)
 local g={promotions={},assigned=nil}
 g.HasPromotion=function(self,promo) assert(promo==211 or promo==212,'HasPromotion needs Hash');return self.promotions[promo]==true end
 g.GetAssignedCity=function(self) return self.assigned end
 g.IsEstablished=function() return false end
 g.GetTurnsToEstablish=function() return 5 end
 governors[hash]=g;return g
end
local pg={
 GetGovernorPoints=function() return points end,
 GetGovernorPointsSpent=function() return spent end,
 HasGovernor=function(_,hash) return governors[hash]~=nil end,
 GetGovernor=function(_,hash) return governors[hash] end,
 CanAppoint=function() return eligible and points>spent end,
 CanEverAppointGovernor=function(_,hash) return eligible and (hash==101 or hash==102) end,
 CanEarnPromotion=function(_,hash,promo) assert(hash==101 and (promo==211 or promo==212));return eligible and points>spent end,
 CanAssignGovernor=function(_,hash,city,check) assert(check==true and city.owner==0);return eligible end,
}
Players[0].GetGovernors=function() return pg end
PlayerOperations={APPOINT_GOVERNOR=1,PROMOTE_GOVERNOR=2,ASSIGN_GOVERNOR=3,
 PARAM_GOVERNOR_TYPE='governor',PARAM_GOVERNOR_PROMOTION_TYPE='promotion',PARAM_CITY_DEST='city',PARAM_PLAYER_ONE='owner'}
function applyGovernor(req)
 local hash=GameInfo.Governors[req.governor].Hash
 if req.op==1 then addGovernor(hash);spent=spent+1
 elseif req.op==2 then governors[hash].promotions[GameInfo.GovernorPromotions[req.promotion].Hash]=true;spent=spent+1
 else governors[hash].assigned=cities[req.city] end
end
UI.RequestPlayerOperation=function(owner,op,params)
 assert(owner==0 and (params.governor==1 or params.governor==2),'request needs Index')
 params.op=op;table.insert(submissions,params)
 if not deferred then applyGovernor(params) end
 if fail_request then error('native governor operation failed after entry') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lua.eval('#submissions') > before:
            if self.cancel_reply:
                raise asyncio.CancelledError()
            if self.lose_reply:
                self.lose_reply = False
                raise OSError('native governor operation ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('method,args,setup', [
    ('appoint_governor', (GOV,), 'addGovernor(101)'),
    ('promote_governor', (GOV, PROMO), 'addGovernor(101).promotions[211]=true'),
    ('assign_governor', (GOV, 65537), 'addGovernor(101).assigned=cities[65537]'),
])
def test_satisfied_governor_intent_is_noop_even_without_titles_or_eligibility(method,args,setup):
    conn = GovernorConn(); state = GameState(conn)
    conn.lua.execute(setup+'; points=0; eligible=false')
    result = asyncio.run(getattr(state,method)(*args))
    assert result.startswith('GOVERNOR_UNCHANGED|'), result
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval('#submissions') == conn.lua.eval('spent') == 0
    assert state.pending_action_summary is None


def test_pending_governor_request_blocks_other_mutations_but_allows_state_queries():
    conn = GovernorConn(); state = GameState(conn); ctx = make_ctx(game=state)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.appoint_governor(GOV))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.appoint_governor('GOVERNOR_THE_DEFENDER'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.assign_governor(ctx,GOV,65537))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.promote_governor(GOV,PROMO))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.end_turn(ctx))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('pending_governor'))
    assert asyncio.run(state.get_governors()).points_spent == 0
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_kind == 'appoint_governor'


@pytest.mark.parametrize("method,args,old,new", [
    ("assign_governor", (GOV, 65537), "target_owner:0", "target_owner:5"),
    ("assign_governor", (GOV, 65537), "city:65537", "city:65538"),
    ("assign_governor", (GOV, 65537), "established:false,turns:unknown", "established:true,turns:4"),
    ("promote_governor", (GOV, PROMO), PROMO, "GOVERNOR_EDUCATOR_RESEARCHER"),
    ("appoint_governor", (GOV,), "spent:1", "spent:-1"),
])
def test_governor_receipt_must_match_the_original_operation(method, args, old, new):
    class DamagedReceipt(GovernorConn):
        damaged = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if self.damaged and any(r.startswith("GOVERNOR_CONFIRMED|") for r in rows):
                assert any(old in r for r in rows)
                return [r.replace(old, new) for r in rows]
            return rows

    conn = DamagedReceipt()
    if method != "appoint_governor":
        conn.lua.execute("addGovernor(101)")
    state = GameState(conn)
    request = getattr(state, method)
    assert "OUTCOME_UNKNOWN" in asyncio.run(request(*args))
    assert state.pending_action_kind == method
    conn.damaged = False
    assert "OUTCOME_UNKNOWN" not in asyncio.run(request(*args))
    assert state.pending_action_kind is None
    assert conn.lua.eval("#submissions") == 1


def idle_governor():
    conn = GovernorConn()
    conn.lua.execute("""
points,spent,considered,blocker,reviews=15,15,false,81,0
local g=addGovernor(101)
g.GetNeutralizedTurns=function()return 2 end
EndTurnBlockingTypes={ENDTURN_BLOCKING_GOVERNOR_IDLE=81}
NotificationManager={GetFirstEndTurnBlocking=function(m)assert(m==0);return blocker end}
local pg=Players[0]:GetGovernors()
pg.HasTitleBeenConsidered=function()return considered end
pg.SetTitleConsidered=function(_,v)
 assert(v==true);reviews=reviews+1
 if not deferred then considered=true;blocker=0 end
 if refused then return false end
end
""")
    return conn, GameState(conn)


def test_neutralized_governor_review_clears_only_the_idle_reminder():
    conn, game = idle_governor()
    assert asyncio.run(game.review_governor_idle()).startswith("GOVERNOR_IDLE_REVIEWED|")
    assert conn.lua.eval("considered and blocker==0 and points==15 and spent==15 and #submissions==0")
    assert conn.lua.eval("governors[101].assigned==nil and governors[101]:GetNeutralizedTurns()==2")
    assert "GOVERNOR_IDLE_REFUSED" in asyncio.run(game.review_governor_idle())
    assert conn.lua.eval("reviews")==1


@pytest.mark.parametrize("setup", ["considered=true", "considered=nil", "blocker=80", "blocker=nil",
                                  "spent=16", "spent=nil", "busy=true", "busy=nil"])
def test_idle_review_preflight_fails_without_touching_other_choices(setup):
    conn, game = idle_governor()
    conn.lua.execute(setup)
    assert "GOVERNOR_IDLE_REFUSED" in asyncio.run(game.review_governor_idle())
    assert game.pending_action_summary is None and conn.lua.eval("reviews+#submissions")==0


@pytest.mark.parametrize("change", ["blocker=81", "considered=false", "spent=14", "points=16", "seed=73", "turn=42"])
def test_idle_review_confirmation_keeps_original_turn_and_title_totals(change):
    conn, game = idle_governor()
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle())
    conn.lua.execute("considered=true;blocker=0;" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle())
    assert game.pending_action_summary and conn.lua.eval("reviews")==1


@pytest.mark.parametrize("method,args,setup", [
    ("appoint_governor", (GOV,), ""),
    ("assign_governor", (GOV,65537), "addGovernor(101)"),
    ("promote_governor", (GOV,PROMO), "addGovernor(101)"),
])
def test_native_governor_false_does_not_confirm_even_if_effects_match(method,args,setup):
    conn=GovernorConn()
    conn.lua.execute(setup + """
local submit=UI.RequestPlayerOperation
UI.RequestPlayerOperation=function(...) submit(...);return false end
""")
    game=GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(getattr(game,method)(*args))
    assert game.pending_action_summary and conn.lua.eval("#submissions")==1


def opportunity():
    conn, game = idle_governor()
    conn.lua.execute("EndTurnBlockingTypes.ENDTURN_BLOCKING_GOVERNOR_OPPORTUNITY=82;blocker=82;points=21")
    return conn, game


def test_opportunity_requires_explicit_matching_title_balance():
    conn, game = opportunity()
    for args in [(), (7,), (True,), (0,)]:
        assert "REFUSED" in asyncio.run(game.review_governor_idle(*args))
    assert conn.lua.eval("reviews")==0
    assert "GOVERNOR_TITLES_KEPT|remaining:6" in asyncio.run(game.review_governor_idle(6))
    assert conn.lua.eval("considered and points==21 and spent==15 and reviews==1 and #submissions==0")


def test_unconfirmed_opportunity_cannot_become_an_idle_review():
    conn, game = opportunity()
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle(6))
    conn.lua.execute("considered=true;blocker=81")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle())
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle(5))
    assert "GOVERNOR_TITLES_KEPT" in asyncio.run(game.review_governor_idle(6))
    assert conn.lua.eval("reviews")==1


@pytest.mark.parametrize("change", [
    "turn=42", "busy=true", "blocker=0", "Game.GetWinningTeam=function()return 1 end",
    "considered=true", "points=16",
])
def test_idle_must_still_be_current_after_balance_observation(change):
    conn,game=idle_governor()
    conn.lua.execute("Players[0]:GetGovernors().GetGovernorPointsSpent=function() "+change+";return spent end")
    assert "REFUSED" in asyncio.run(game.review_governor_idle())
    assert conn.lua.eval("reviews")==0


@pytest.mark.parametrize("change", ["turn=42", "busy=true", "Game.GetWinningTeam=function()return 3 end",
                                    "spent=1", "GameInfo.Governors[101].Index=2"])
def test_governor_preflight_cannot_spend_in_a_different_state(change):
    conn=GovernorConn()
    conn.lua.execute("Players[0]:GetGovernors().CanEverAppointGovernor=function() "+change+";return true end")
    assert "REFUSED" in asyncio.run(GameState(conn).appoint_governor(GOV))
    assert conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("change", ["cities[65537].owner=2", "cities[65537].x=11", "cities[65537].id=131073"])
def test_assignment_rechecks_the_city_after_permission(change):
    conn=GovernorConn()
    conn.lua.execute("addGovernor(101);Players[0]:GetGovernors().CanAssignGovernor=function() "+change+";return true end")
    assert "REFUSED" in asyncio.run(GameState(conn).assign_governor(GOV,65537))
    assert conn.lua.eval("#submissions")==0


@pytest.mark.parametrize("change", ["turn=42", "busy=true", "GameInfo.Governors[101].Hash=102", "points=0"])
def test_governor_readback_cannot_certify_a_mixed_observation(change):
    conn=GovernorConn()
    conn.lua.execute("Players[0]:GetGovernors().GetGovernorPointsSpent=function() if #submissions>0 then "+change+" end;return spent end")
    game=GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.appoint_governor(GOV))
    assert game.pending_action_summary and conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("change", [
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "Players[0].IsTurnActive=function()return 1 end",
])
def test_governor_operations_need_local_control(change):
    conn, game = opportunity()
    conn.lua.execute(change)
    review = asyncio.run(game.review_governor_idle(6))
    appointment = asyncio.run(game.appoint_governor("GOVERNOR_THE_DEFENDER"))
    assert 'REFUSED' in review and 'REFUSED' in appointment
    assert conn.lua.eval("reviews==0 and #submissions==0")


@pytest.mark.parametrize("method,args,setup", [
    ("appoint_governor", (GOV,), "pg.CanEverAppointGovernor=function() eligible=false;return true end"),
    ("promote_governor", (GOV, PROMO), "addGovernor(101); pg.CanEarnPromotion=function() pg.CanEarnPromotion=function()return false end;return true end"),
    ("assign_governor", (GOV, 65537), "addGovernor(101);pg.CanAssignGovernor=function() pg.CanAssignGovernor=function()return false end;return true end"),
    ("assign_governor", (GOV, 65537), "addGovernor(101);pg.CanAssignGovernor=function() governors[101]=nil;return true end"),
    ("promote_governor", (GOV, PROMO), "addGovernor(101);pg.CanEarnPromotion=function() governors[101].promotions[211]=true;return true end"),
])
def test_governor_permission_must_survive_the_final_read(method, args, setup):
    conn = GovernorConn()
    conn.lua.execute("local pg=Players[0]:GetGovernors();"+setup)
    result = asyncio.run(getattr(GameState(conn), method)(*args))
    assert 'REFUSED' in result and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("method,args,change", [
    ("assign_governor", (GOV,65537), "PARAM_CITY_DEST=PlayerOperations.PARAM_PLAYER_ONE"),
    ("promote_governor", (GOV,PROMO), "PARAM_GOVERNOR_PROMOTION_TYPE=PlayerOperations.PARAM_GOVERNOR_TYPE"),
    ("promote_governor", (GOV,PROMO), "PROMOTE_GOVERNOR=PlayerOperations.ASSIGN_GOVERNOR"),
    ("assign_governor", (GOV,65537), "ASSIGN_GOVERNOR=false"),
])
def test_ambiguous_governor_command_never_reaches_the_engine(method, args, change):
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101); PlayerOperations."+change+
                     ";UI.RequestPlayerOperation=function(_,op,params) table.insert(submissions,{op=op}) end")
    reply = asyncio.run(getattr(GameState(conn), method)(*args))
    assert conn.lua.eval("#submissions") == 0 and "REFUSED" in reply


def test_title_read_cannot_retarget_the_promotion_parameter():
    conn = GovernorConn()
    conn.lua.execute("""
addGovernor(101)
Players[0]:GetGovernors().GetGovernorPoints=function()
 PlayerOperations.PARAM_GOVERNOR_PROMOTION_TYPE="another_key";return points
end
""")
    assert "REFUSED" in asyncio.run(GameState(conn).promote_governor(GOV, PROMO))
    assert conn.lua.eval("#submissions") == 0


def test_assignment_names_the_displaced_governor_only_after_observing_the_vacancy():
    conn = GovernorConn()
    conn.lua.execute("addGovernor(101); addGovernor(102).assigned=cities[65537]")
    game = GameState(conn)
    # A partial update: the incoming governor has arrived but the incumbent is still there.
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.assign_governor(GOV, 65537))
    conn.lua.execute("governors[102].assigned=nil")
    reply = asyncio.run(game.assign_governor(GOV, 65537))
    assert "displaced:GOVERNOR_THE_DEFENDER,now:unassigned" in reply
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "governors[101].assigned=cities[65538]",
    "governors[101].assigned=cities[65537]",
    "governors[102].assigned=cities[65537]",
    "governors[101].assigned=false",
])
def test_assignment_requires_the_original_source_and_destination_occupant(change):
    conn = GovernorConn()
    conn.lua.execute("""
addGovernor(101);addGovernor(102)
local pg=Players[0]:GetGovernors()
pg.CanAssignGovernor=function() """ + change + """;return true end
""")
    assert "REFUSED" in asyncio.run(GameState(conn).assign_governor(GOV, 65537))
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "governors[101].assigned=nil",
    "governors[102].assigned=cities[65537]",
    "cities[65537].x=4",
    "__civmcpGovernor=nil",
    "__civmcpGovernor.returned=false",
])
def test_assignment_is_still_current_after_progress_read(change):
    conn = GovernorConn()
    conn.lua.execute("addGovernor(102); addGovernor(101).IsEstablished=function() " + change + ";return true end")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(GOV, 65537))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("condition", ["false", "#submissions==0"])
def test_promotions_must_belong_to_the_named_governor(condition):
    conn = GovernorConn()
    conn.lua.execute("""
addGovernor(101)
local original=GameInfo.GovernorPromotionSets
GameInfo.GovernorPromotionSets=function()
 if """ + condition + """ then return original() end
 return function() end
end
""")
    state = GameState(conn)
    result = asyncio.run(state.promote_governor(GOV, PROMO))
    if condition == "false":
        assert "REFUSED" in result and conn.lua.eval("#submissions") == 0
    else:
        assert "OUTCOME_UNKNOWN" in result and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["spent=0", "governors[101]=nil", "__civmcpGovernor=nil"])
def test_promotion_readback_cannot_outlive_its_title_or_receipt(change):
    conn = GovernorConn()
    conn.lua.execute("""
local g=addGovernor(101)
local previous=g.HasPromotion
g.HasPromotion=function(self,promo)
 if #submissions>0 then """ + change + """ end
 return previous(self,promo)
end
""")
    result = asyncio.run(GameState(conn).promote_governor(GOV, PROMO))
    assert "OUTCOME_UNKNOWN" in result and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["__civmcpIdleReview=nil", "__civmcpIdleReview.returned=false",
                                    "blocker=82", "considered=false"])
def test_governor_review_still_applies_after_reading_title_totals(change):
    conn, game = opportunity()
    conn.lua.execute("""
Players[0]:GetGovernors().GetGovernorPointsSpent=function()
 if reviews>0 then """ + change + """ end
 return spent
end
""")
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.review_governor_idle(6))
    assert conn.lua.eval("reviews") == 1


@pytest.mark.parametrize("code", ["GOVERNOR_REFUSED", "GOVERNOR_IDLE_REFUSED"])
def test_governor_refusal_points_to_native_eligibility_and_owned_promotions(code):
    from civ_mcp.results import command_disposition

    action = "review_governor_idle" if code == "GOVERNOR_IDLE_REFUSED" else "promote_governor"
    result = command_disposition(action, {}, {}, {"code": code, "message": "refused"}, readonly=False)
    assert result["next_command"] == "governor list --include-ineligible"
