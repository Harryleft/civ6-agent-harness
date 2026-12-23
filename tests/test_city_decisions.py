"""City decisions through public MCP/GameState and real Lua 5.1."""
from civ_api import patch_runtime
import asyncio
import pytest
from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class DecisionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={CityCommandStarted=event(),CityRemovedFromMap=event(),CityTransfered=event()}
CityCommandTypes={DESTROY=71}
CityDestroyDirectives={KEEP=1,REJECT=2,RAZE=3,LIBERATE_FOUNDER=4,LIBERATE_PREVIOUS_OWNER=5}
UnitOperationTypes={PARAM_FLAGS='flags'}
PlayerManager={GetFreeCitiesPlayerID=function() return 62 end}
Locale={Lookup=function(v) return v end}
cityRows={}
function addCity(id,owner,x,y)
 local c={id=id,owner=owner,x=x,y=y,founder=2,previous=3,allowed=true}
 c.GetID=function(self) return self.id end
 c.GetOwner=function(self) return self.owner end
 c.GetX=function(self) return self.x end
 c.GetY=function(self) return self.y end
 c.GetOriginalOwner=function(self) return self.founder end
 c.GetOwnerBeforeOccupation=function(self) return self.previous end
 c.GetName=function() return 'CAPTURED_CITY' end
 c.GetPopulation=function() return 4 end
 table.insert(cityRows,c);return c
end
first=addCity(65537,0,10,10);second=addCity(65538,0,20,20)
captured={first,second};rebelled={}
function cityAt(x,y)
 for _,c in ipairs(cityRows) do if not c.removed and c.x==x and c.y==y then return c end end
end
for _,owner in ipairs({0,2,3,62}) do
 local o=owner
 local cities={FindID=function(self,id)
  for _,c in ipairs(cityRows) do if not c.removed and c.owner==o and c.id==id then return c end end
 end, GetNextCapturedCity=function() return captured[1] end, GetNextRebelledCity=function() return rebelled[1] end}
 Players[o]=Players[o] or {};Players[o].GetCities=function() return cities end
end
Map={GetPlot=function(x,y) return {GetIndex=function() return x*100+y end} end}
function applyDecision(c,flag)
 Events.CityCommandStarted.Fire(c.owner,c.id,c.owner,0,71,999)
 if captured[1]==c then table.remove(captured,1) else table.remove(rebelled,1) end
end
CityManager={GetCityAt=cityAt,
 CanStartCommand=function(c,command,params)
  assert(command==71 and params.flags);return c.allowed
 end,
 RequestCommand=function(c,command,params)
  assert(command==71);table.insert(submissions,{id=c.id,flag=params.flags})
  if not deferred then applyDecision(c,params.flags) end
  if fail_request then error('native command threw') end
 end}
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        result=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('effect applied; response lost')
        return result


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


@pytest.mark.parametrize('action,target,flag',[
    ('reject',62,2),('liberate_founder',2,4),('liberate_previous',3,5),
])
def test_transfer_decision_binds_precommand_owner_and_original_city_heritage(action,target,flag):
    conn=DecisionConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    if action=='reject': conn.lua.execute('rebelled=captured;captured={}')
    conn.lua.execute(f'''
local baseApply=applyDecision
function applyDecision(c,flag)
 baseApply(c,flag);assert(flag=={flag})
 local x,y,founder=c.x,c.y,c.founder
 c.removed=true
 local new=addCity(196609,{target},x,y);new.founder=founder
 Events.CityTransfered.Fire({target},new.id)
 c.GetOriginalOwner=function() error('transferred userdata') end
 c.GetOwnerBeforeOccupation=function() error('transferred userdata') end
 c.GetID=function() error('transferred userdata') end
end
''')
    conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.city_action(ctx,65537,action))
    assert asyncio.run(server.city_action(ctx,65537,action)).startswith(action.upper()+'|city:65537|')
    assert conn.lua.eval('cityAt(10,10).owner')==target
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('city_id,action',[(True,'keep'),(-1,'keep'),('65537','keep'),(65537,[]),(65537,None),(65537,'annex')])
def test_invalid_direct_city_decision_is_zero_submit(city_id,action):
    conn=DecisionConn();state=GameState(conn)
    assert 'INVALID_CITY_DECISION' in asyncio.run(state.resolve_city_capture(city_id,action))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('effect',[
    'first.removed=true',
    'Events.CityRemovedFromMap.Fire(0,65537)',
    'first.removed=true;Events.CityRemovedFromMap.Fire(0,65538)',
    'first.removed=true;Events.CityRemovedFromMap.Fire(2,65537)',
    'first.removed=true;Events.CityRemovedFromMap.Fire(0,65537);addCity(131073,0,10,10)',
])
def test_raze_needs_matching_removal_and_empty_original_city_plot(effect):
    conn=DecisionConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.resolve_city_capture(65537,'raze'))
    conn.lua.execute('applyDecision(first,3);'+effect)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.resolve_city_capture(65537,'raze'))
    assert conn.lua.eval('#submissions')==1


def test_delayed_liberation_uses_original_owner_snapshot_even_after_old_entity_disappears():
    conn=DecisionConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.resolve_city_capture(65537,'liberate_previous'))
    conn.lua.execute('applyDecision(first,5);first.removed=true;addCity(196609,3,10,10);first.previous=2')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.resolve_city_capture(65537,'liberate_previous'))
    conn.lua.execute('Events.CityTransfered.Fire(3,196609)')
    assert asyncio.run(state.resolve_city_capture(65537,'liberate_previous')).startswith('LIBERATE_PREVIOUS|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('change',[
    'captured={second}',
    'first.allowed=false',
    'busy=true',
])
def test_city_must_still_be_pending_and_eligible_after_observer_registration(change):
    conn=DecisionConn();state=GameState(conn)
    conn.lua.execute('local add=Events.CityCommandStarted.Add;Events.CityCommandStarted.Add=function(h) add(h);'+change+' end')
    result=asyncio.run(state.resolve_city_capture(65537,'raze'))
    assert 'CITY_DECISION_REFUSED' in result and 'OUTCOME_UNKNOWN' not in result
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize("change", [
    "params.flags=CityDestroyDirectives.RAZE", "params.extra=1", "captured={second}",
    "CityDestroyDirectives.KEEP=CityDestroyDirectives.RAZE", "busy=true",
])
def test_final_eligibility_cannot_redirect_a_keep_request(change):
    conn = DecisionConn()
    conn.lua.execute("""
local count=0
CityManager.CanStartCommand=function(city,cmd,params)
 count=count+1
 if count==2 then """ + change + """ end
 return true
end""")
    result = asyncio.run(GameState(conn).resolve_city_capture(65537, "keep"))
    assert conn.lua.eval("#submissions") == 0, (conn.lua.eval("submissions[1].flag"), result)
    assert "CITY_DECISION_REFUSED" in result


def test_raze_receipt_cannot_come_from_rebellion(monkeypatch):
    conn = DecisionConn()
    conn.lua.execute("local apply=applyDecision;applyDecision=function(c,flag) apply(c,flag);c.removed=true;Events.CityRemovedFromMap.Fire(0,65537) end")
    original = conn.execute_write

    async def wrong_source(code):
        return [line.replace("|captured", "|rebelled") if line.startswith("CITY_DECISION_CONFIRMED|") else line
                for line in await original(code)]

    monkeypatch.setattr(conn, "execute_write", wrong_source)
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.resolve_city_capture(65537, "raze"))
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 1
