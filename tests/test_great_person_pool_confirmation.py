"""Public GP tools and GameState execute real Lua against the native engine seam."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import app_of, make_ctx
from test_unit_readiness import ReadyConn


class GreatPeopleConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
units={}
points,gold,faith=150,1000,700
allowed=true
recruitCost,rejectCost,goldCost,faithCost=100,20,400,250
current={{Individual=42,Class=3,Cost=100}}
passed={}
YieldTypes={GOLD=2,FAITH=5}
PlayerOperations={PARAM_GREAT_PERSON_INDIVIDUAL_TYPE='individual',PARAM_YIELD_TYPE='yield',
 RECRUIT_GREAT_PERSON=10,PATRONIZE_GREAT_PERSON=11,REJECT_GREAT_PERSON=12}
GameInfo.GreatPersonIndividuals={[42]={Name='Einstein'},[43]={Name='Next scientist'}}
Locale={Lookup=function(s) return s end}
function addGP(id,individual)
 local u={id=id,individual=individual,owner=0}
 u.GetID=function(self) return self.id end
 u.GetOwner=function(self) return self.owner end
 u.GetGreatPerson=function(self) return {GetIndividual=function() return self.individual end} end
 units[id]=u
end
function available(individual)
 for _,e in ipairs(current) do
  if e.Individual==individual then
   return not passed[individual] and (e.Claimant==nil or e.Claimant==-1 or e.Claimant==0)
  end
 end
 return false
end
gp={
 GetTimeline=function() return current end,
 CanRecruitPerson=function(_,owner,id) return allowed and available(id) and points>=recruitCost end,
 CanRejectPerson=function(_,owner,id) return allowed and available(id) and points>=recruitCost end,
 GetRejectCost=function(_,owner,id) return rejectCost end,
 CanPatronizePerson=function(_,owner,id,y) return allowed and available(id) and ((y==2 and gold>=goldCost) or (y==5 and faith>=faithCost)) end,
 GetPatronizeCost=function(_,owner,id,y) return y==2 and goldCost or faithCost end,
}
Game.GetGreatPeople=function() return gp end
Players[0].GetGreatPeoplePoints=function() return {GetPointsTotal=function(_,class) assert(class==3);return points end} end
Players[0].GetTreasury=function() return {GetGoldBalance=function() return gold end} end
Players[0].GetReligion=function() return {GetFaithBalance=function() return faith end} end
function applyPool(op,p)
 assert(p.individual==42)
 if op==12 then
  passed[p.individual]=true;points=points-rejectCost
 else
  if op==10 then points=points-recruitCost
  elseif p.yield==2 then gold=gold-goldCost
  else faith=faith-faithCost end
  addGP(262144,p.individual)
  current={{Individual=43,Class=3,Cost=200}}
 end
end
UI.RequestPlayerOperation=function(owner,op,p)
 assert(owner==0)
 table.insert(submissions,{op=op,params=p})
 if not deferred then applyPool(op,p) end
 if fail_request then error('native operation entered then failed') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('native GP operation ran; response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def _t239_last_engineer(conn):
    conn.lua.execute('''
points,recruitCost=893,880
current={{Individual=53,Class=2,Cost=880,Claimant=0}}
GameInfo.GreatPersonIndividuals[53]={Name='Charles Correa'}
GameInfo.GreatPersonClasses={[2]={GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'}}
Players[0].GetGreatPeoplePoints=function()
 return {GetPointsTotal=function(_,class) assert(class==2);return points end}
end
function applyPool(op,p)
 assert(op==10 and p.individual==53)
 points=67;addGP(4325383,53)
 current={{Class=2,Cost=2147483647}}
end
''')


def test_t239_last_engineer_receipt_separates_quote_from_observed_point_change():
    conn=GreatPeopleConn();_t239_last_engineer(conn)
    state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    result=asyncio.run(server.recruit_great_person(ctx,53))
    assert result.startswith('RECRUITED|Charles Correa|individual:53|')
    assert 'gp_points_quote:880|gp_points_net_change:-826|unit:4325383' in result
    assert 'gp_points_cost:' not in result
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is None


@pytest.mark.parametrize('method,currency,prefix,resource,remaining', [
    ('recruit_great_person', None, 'RECRUITED|', 'points', 50),
    ('patronize_great_person', 'YIELD_GOLD', 'PATRONIZED|', 'gold', 600),
    ('patronize_great_person', 'YIELD_FAITH', 'PATRONIZED|', 'faith', 450),
    ('reject_great_person', None, 'REJECTED|', 'points', 130),
])
@pytest.mark.parametrize('claimant', [None, -1, 0])
def test_normal_public_actions_confirm_native_resource_and_original_individual(method, currency, prefix, resource, remaining, claimant):
    conn = GreatPeopleConn(); state = GameState(conn); ctx = make_ctx(); app_of(ctx).game = state
    if claimant is not None:
        conn.lua.execute(f'current[1].Claimant={claimant}')
    args = (42,) if currency is None else (42, currency)
    result = asyncio.run(getattr(server, method)(ctx, *args))
    assert result.startswith(prefix)
    assert 'individual:42' in result
    assert conn.lua.eval(resource) == remaining
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('submissions[1].params.individual') == 42
    assert state.pending_action_summary is None


@pytest.mark.parametrize('id,currency', [(-1, 'YIELD_GOLD'), (True, 'YIELD_GOLD'), (42, 'YIELD_SCIENCE')])
def test_invalid_public_intent_never_submits(id, currency):
    conn = GreatPeopleConn(); state = GameState(conn)
    assert asyncio.run(state.patronize_great_person(id, currency)).startswith('Error: INVALID_')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


def _t195_scientist_successor(conn):
    conn.lua.execute('''
points,recruitCost=1232.8515625,1145
current={{Individual=146,Class=3,Cost=1145,Claimant=0}}
GameInfo.GreatPersonIndividuals[146]={Name='Abdus Salam',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}
GameInfo.GreatPersonIndividuals[148]={Name='Next scientist',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}
GameInfo.GreatPersonClasses={[3]={GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}}
function applyPool(op,p)
 assert(op==10 and p.individual==146)
 points=100;addGP(6291465,146)
 current={{Individual=148,Class=3,Cost=1145,Claimant=-1}}
end
''')


@pytest.mark.parametrize('change', [
    'current={}',
    'current={{Individual=148,Class=4,Cost=1145}}',
    'current={{Individual=148,Class=3,Cost=1145},{Individual=148,Class=3,Cost=1145}}',
    'current={{Individual=148,Class=3,Cost=1145},{Class=3,Cost=2147483647}}',
    'current[1].Individual=-1', 'current[1].Individual=148.5',
    'current[1].Individual="148"', 'current[1].Cost=nil', 'current[1].Cost=0/0',
    'GameInfo.GreatPersonIndividuals[148]=nil',
    'GameInfo.GreatPersonIndividuals[148].GreatPersonClassType="GREAT_PERSON_CLASS_ENGINEER"',
    'GameInfo.GreatPersonClasses=nil',
    'current[2]={Individual=146,Class=4,Cost=1145}',
    'gp.CanRecruitPerson=function() return true end',
    'gp.CanRecruitPerson=function() return nil end',
    'units={}', 'units[6291465].individual=148', 'units[6291465].owner=1',
    'addGP(6291466,146)', 'points=1233', 'busy=true',
    '__civmcpGPPool.returned=false', '__civmcpGPPool.entered=false',
    '__civmcpGPPool.token="different-request"', 'turn=42', 'seed=123',
])
def test_successor_points_exception_requires_original_request_unique_person_and_valid_native_pool(change):
    conn = GreatPeopleConn(); _t195_scientist_successor(conn)
    state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(146))
    conn.lua.execute('applyPool(submissions[1].op,submissions[1].params);' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(146))
    assert state.pending_action_kind == 'recruit_great_person'
    assert conn.lua.eval('#submissions') == 1


def test_preexisting_exact_scientist_does_not_prove_new_successor_recruitment():
    conn = GreatPeopleConn(); _t195_scientist_successor(conn)
    conn.lua.execute('addGP(6291465,146)')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(146))
    assert conn.lua.eval('#submissions') == 1


def test_last_engineer_requires_native_exhaustion_sentinel_to_explain_point_difference():
    conn=GreatPeopleConn();_t239_last_engineer(conn);state=GameState(conn)
    conn.lua.execute("""
local apply=applyPool
function applyPool(op,p) apply(op,p);current[1].Cost=nil end
""")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(53))
    conn.lua.execute('current[1].Cost=2147483647')
    assert asyncio.run(state.recruit_great_person(53)).startswith('RECRUITED|')
    assert conn.lua.eval('#submissions')==1


def test_partial_timeline_cannot_hide_that_the_original_candidate_is_still_present():
    conn=GreatPeopleConn();_t195_scientist_successor(conn);state=GameState(conn)
    conn.lua.execute("""
local apply=applyPool
function applyPool(op,p) apply(op,p);current[3]={Individual=146,Class=4,Cost=1145} end
""")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.recruit_great_person(146))
    conn.lua.execute('current[3]=nil')
    assert asyncio.run(state.recruit_great_person(146)).startswith('RECRUITED|')
    assert conn.lua.eval('#submissions')==1


def test_another_player_claiming_a_free_pass_candidate_does_not_prove_our_rejection():
    conn=GreatPeopleConn();state=GameState(conn)
    conn.lua.execute("""
rejectCost=0
function applyPool(op,p)
 assert(op==12 and p.individual==42)
 current={{Individual=43,Class=3,Cost=200}}
end
gp.GetPastTimeline=function() return {{Individual=42,Class=3,Claimant=1}} end
""")
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.reject_great_person(42))
    assert conn.lua.eval('#submissions')==1 and not conn.lua.eval('passed[42]')


def test_confirm_free_pass_with_the_original_candidate_still_in_the_pool():
    conn=GreatPeopleConn();state=GameState(conn);conn.lua.execute('rejectCost=0')
    assert asyncio.run(state.reject_great_person(42)).startswith('REJECTED|')
    assert conn.lua.eval('passed[42] and #submissions==1')
