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
