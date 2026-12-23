"""Religion selection through public MCP/GameState with real Lua and native state."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class ReligionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_after = None
        self.cancel_after = None
        self.lua.execute('''
pantheon,created,earned,faith=-1,-1,2,100
canPantheon=true
religions={}
takenPantheon,takenBeliefs,takenReligions,tooMany={},{},{},{}
deferredStages={};throwStage=nil
GameInfo.Beliefs={};GameInfo.Religions={}
for _,row in ipairs({
 {Index=1,Hash=101,BeliefType='BELIEF_SPARK',BeliefClassType='BELIEF_CLASS_PANTHEON'},
 {Index=2,Hash=102,BeliefType='BELIEF_FORGE',BeliefClassType='BELIEF_CLASS_PANTHEON'},
 {Index=10,Hash=110,BeliefType='BELIEF_WORK',BeliefClassType='BELIEF_CLASS_FOLLOWER'},
 {Index=11,Hash=111,BeliefType='BELIEF_CHORAL',BeliefClassType='BELIEF_CLASS_FOLLOWER'},
 {Index=20,Hash=120,BeliefType='BELIEF_PROPERTY',BeliefClassType='BELIEF_CLASS_FOUNDER'},
 {Index=21,Hash=121,BeliefType='BELIEF_STEWARDSHIP',BeliefClassType='BELIEF_CLASS_FOUNDER'},
}) do row.Name=row.BeliefType;GameInfo.Beliefs[row.Index]=row;GameInfo.Beliefs[row.Hash]=row;GameInfo.Beliefs[row.BeliefType]=row end
for _,row in ipairs({
 {Index=0,Hash=200,ReligionType='RELIGION_PANTHEON',Pantheon=true,RequiresCustomName=false},
 {Index=4,Hash=204,ReligionType='RELIGION_BUDDHISM',Pantheon=false,RequiresCustomName=false},
 {Index=5,Hash=205,ReligionType='RELIGION_HINDUISM',Pantheon=false,RequiresCustomName=false},
 {Index=6,Hash=206,ReligionType='RELIGION_CUSTOM',Pantheon=false,RequiresCustomName=true},
}) do row.Name=row.ReligionType;GameInfo.Religions[row.Index]=row;GameInfo.Religions[row.Hash]=row;GameInfo.Religions[row.ReligionType]=row end
playerReligion={GetPantheon=function() return pantheon end,GetReligionTypeCreated=function() return created end,
 GetNumBeliefsEarned=function() return earned end,CanCreatePantheon=function() return canPantheon end,
 GetFaithBalance=function() return faith end}
Players[0].GetReligion=function() return playerReligion end
religion={GetReligions=function() return religions end,
 IsInSomePantheon=function(_,id) return takenPantheon[id]==true or pantheon==id end,
 IsInSomeReligion=function(_,id)
  if takenBeliefs[id] then return true end
  for _,r in pairs(religions) do for _,b in pairs(r.Beliefs) do if b==id then return true end end end
  return false
 end,
 IsTooManyForReligion=function(_,belief,rel) return tooMany[belief]==true end,
 HasBeenFounded=function(_,id) return takenReligions[id]==true or created==id end}
Game.GetReligion=function() return religion end
PlayerOperations={FOUND_PANTHEON=10,FOUND_RELIGION=11,ADD_BELIEF=12,
 PARAM_BELIEF_TYPE='belief',PARAM_RELIGION_TYPE='religion',PARAM_INSERT_MODE='insert',VALUE_EXCLUSIVE=1}
Locale={Lookup=function(s) return s end}
function applyReligion(op,p)
 if op==10 then pantheon=GameInfo.Beliefs[p.belief].Index;faith=faith-25
 elseif op==11 then created=GameInfo.Religions[p.religion].Index;religions={{Religion=created,Founder=0,Beliefs={}}}
 else table.insert(religions[1].Beliefs,GameInfo.Beliefs[p.belief].Index) end
end
UI.RequestPlayerOperation=function(owner,op,p)
 assert(owner==0)
 table.insert(submissions,{op=op,params=p})
 if not deferredStages[#submissions] then applyReligion(op,p) end
 if throwStage==#submissions then error('native religion stage entered then threw') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        stage = self.lua.eval('#submissions')
        if stage > before:
            if self.cancel_after == stage:
                self.cancel_after = None
                raise asyncio.CancelledError()
            if self.lose_after == stage:
                self.lose_after = None
                raise OSError(f'native religion stage {stage} applied; reply lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


RELIGION_ARGS = ('RELIGION_BUDDHISM', 'BELIEF_WORK', 'BELIEF_PROPERTY')


@pytest.mark.parametrize('kind', ['pantheon', 'religion'])
def test_already_selected_exact_targets_are_noop_with_original_beliefs_preserved(kind):
    conn = ReligionConn(); state = GameState(conn)
    conn.lua.execute('pantheon=1;canPantheon=false')
    if kind == 'pantheon':
        result = asyncio.run(state.choose_pantheon('BELIEF_SPARK'))
        assert result.startswith('PANTHEON_UNCHANGED|BELIEF_SPARK')
    else:
        conn.lua.execute('created=4;earned=0;religions={{Religion=4,Founder=0,Beliefs={10,20,30}}}')
        result = asyncio.run(state.found_religion(*RELIGION_ARGS))
        assert result.startswith('RELIGION_UNCHANGED|RELIGION_BUDDHISM')
        assert conn.lua.eval('#religions[1].Beliefs') == 3
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'created=5', 'pantheon=2', 'religions[1].Religion=5', 'religions[1].Founder=1',
    'religions[1].Beliefs={11}', 'religions[1].Beliefs={10,20}',
    'religions[1].Beliefs={10,10}', 'religions[1].Beliefs=nil',
])
def test_partial_plan_never_accepts_wrong_religion_or_unrequested_belief_set(setup):
    conn = ReligionConn(); state = GameState(conn); conn.lua.execute('pantheon=1')
    conn.lose_after = 2
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    assert conn.lua.eval('#submissions') == 2
    assert state.pending_action_kind == 'found_religion'


@pytest.mark.parametrize('change,restore', [
    ('seed=123', 'seed=719665280'), ('turn=42', 'turn=41'),
    ('PlayerConfigurations[1]=PlayerConfigurations[0];Game.GetLocalPlayer=function() return 1 end', 'Game.GetLocalPlayer=function() return 0 end'),
])
def test_world_turn_and_owner_changes_prevent_continuation_even_after_return(change, restore):
    conn = ReligionConn(); state = GameState(conn); conn.lua.execute('pantheon=1'); conn.lose_after = 1
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    conn.lua.execute(restore)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.found_religion(*RELIGION_ARGS))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("old,new", [
    ("BELIEF_SPARK", "BELIEF_FORGE"), ("RELIGION_BUDDHISM", "RELIGION_HINDUISM"),
    ("BELIEF_WORK", "BELIEF_CHORAL"), ("BELIEF_PROPERTY", "BELIEF_STEWARDSHIP")])
def test_religion_receipt_must_match_original_arguments(monkeypatch, old, new):
    conn = ReligionConn()
    conn.lua.execute('pantheon=1;canPantheon=false;created=4;earned=0;religions={{Religion=4,Founder=0,Beliefs={10,20,30}}}')
    original = conn.execute_write

    async def wrong(code):
        return [line.replace(old, new) if line.startswith("RELIGION_PLAN_CONFIRMED|") else line
                for line in await original(code)]

    monkeypatch.setattr(conn, "execute_write", wrong)
    state = GameState(conn)
    result = asyncio.run(state.choose_pantheon(old) if old == "BELIEF_SPARK" else state.found_religion(*RELIGION_ARGS))
    assert "OUTCOME_UNKNOWN" in result
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 0
