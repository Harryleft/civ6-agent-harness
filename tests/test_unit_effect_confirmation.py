"""Public unit effects execute real Lua; only native engine and transport are simulated."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class EffectConn(ReadyConn):
    async def execute_read(self, code):
        return await ReadyConn.execute_write(self, code)

    def __init__(self, kind='great_person'):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
function event()
 local handlers={}
 return {Add=function(f) handlers[f]=true end,Remove=function(f) handlers[f]=nil end,
  Fire=function(...) for f in pairs(handlers) do f(...) end end,
  Count=function() local n=0;for _ in pairs(handlers) do n=n+1 end;return n end}
end
Events={UnitGreatPersonActivated=event(),UnitRemovedFromMap=event(),UnitOperationStarted=event()}
u=units[196608];u.kind=1;u.individual=42;u.class=3;u.charges=2;u.spreads=2;u.religion=4;u.owner=0
u.x=19;u.y=17
u.GetX=function(self) return self.x end
u.GetY=function(self) return self.y end
u.GetOwner=function(self) return self.owner end
u.GetType=function(self) return self.kind end
u.GetName=function() return 'Test unit' end
u.GetSpreadCharges=function(self) return self.spreads end
u.GetReligionType=function(self) return self.religion end
u.GetGreatPerson=function(self) return {GetIndividual=function() return self.individual end,
 GetClass=function() return self.class end,GetActionCharges=function() return self.charges end} end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end,
 FindID=function(_,id) return units[id] end} end
GameInfo.Units={[1]={UnitType='UNIT_GREAT_SCIENTIST'},[2]={UnitType='UNIT_GREAT_PROPHET'},[3]={UnitType='UNIT_MISSIONARY'}}
GameInfo.UnitCommands={UNITCOMMAND_ACTIVATE_GREAT_PERSON={Hash=30}}
GameInfo.UnitOperations.UNITOPERATION_FOUND_RELIGION={Hash=31}
GameInfo.UnitOperations.UNITOPERATION_SPREAD_RELIGION={Hash=32}
UnitOperationTypes={PARAM_X='x',PARAM_Y='y'}
OperationResultsTypes={NO_TARGETS=0}
UnitOperationResults={PLOTS='plots',MODIFIERS='modifiers',MODIFIER_IS_TARGET=1}
Locale={Lookup=function(s) return s end}
city={id=65539,owner=1,x=20,y=17,pressure=100,majority=2}
city.GetID=function(self) return self.id end
city.GetOwner=function(self) return self.owner end
city.GetX=function(self) return self.x end
city.GetY=function(self) return self.y end
city.GetReligion=function(self) return {GetTotalPressureOnCity=function(_,religion) assert(religion==4);return self.pressure end,
 GetReligionsInCity=function() return {{Religion=4,Pressure=self.pressure}} end,
 GetMajorityReligion=function() return self.majority end} end
CityManager={GetCityAt=function(x,y) if city and x==city.x and y==city.y then return city end end}
Map={GetPlotByIndex=function(id) if id==300 then return {GetX=function() return 20 end,GetY=function() return 17 end} end end}
targets={plots={300},modifiers={1}}
UnitManager.GetOperationTargets=function(unit,op) assert(unit.id==196608 and op==32);return targets end
beliefs,createdReligion,hasProphet=0,-1,true
Players[0].GetReligion=function() return {GetNumBeliefsEarned=function() return beliefs end,
 GetReligionTypeCreated=function() return createdReligion end,HasReligiousFoundingUnit=function()
  if unreadable_founding_flag then error('founding flag unreadable') end
  return hasProphet
 end} end
UnitManager.CanStartCommand=function(unit,op,visible,results) assert(visible==nil or visible==false);return unit.allowed end
UnitManager.CanStartOperation=function(unit,op,params,targets,results) return unit.allowed end
function removeUnit()
 units[196608]=nil
 Events.UnitRemovedFromMap.Fire(0,196608)
 -- Native consumed userdata is invalid; callbacks/readback must use numeric IDs.
 for k,v in pairs(u) do if type(v)=='function' then u[k]=function() error('destroyed unit userdata accessed') end end end
end
function applyEffect(op)
 if op==30 then
  u.charges=u.charges-1
  Events.UnitGreatPersonActivated.Fire(0,196608,u.class,u.individual)
  if u.charges==0 then removeUnit() end
 elseif op==31 then
  Events.UnitOperationStarted.Fire(0,196608,31)
  beliefs=2;hasProphet=true;removeUnit()
 else
  Events.UnitOperationStarted.Fire(0,196608,32)
  u.spreads=u.spreads-1;city.pressure=300
  if u.spreads==0 then removeUnit() end
 end
end
function request(unit,op,p)
 table.insert(submissions,{id=unit.id,op=op,params=p})
 if not deferred then applyEffect(op) end
 if fail_request then error('native operation entered then failed') end
end
UnitManager.RequestCommand=request
UnitManager.RequestOperation=request
''')
        if kind == 'prophet':
            self.lua.execute('u.kind=2;u.class=7;u.charges=0;hasProphet=false')
        elif kind == 'spread':
            self.lua.execute('u.kind=3')

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('native effect applied; reply lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


CASES = [
    ('great_person', 'activate', 'activate_great_person', 30, 'GP_ACTIVATED|'),
    ('prophet', 'activate', 'activate_great_person', 31, 'RELIGION_FOUNDING_READY|'),
    ('spread', 'spread_religion', 'spread_religion', 32, 'RELIGION_SPREAD|'),
]


@pytest.mark.parametrize('kind,action,method,op,prefix', CASES)
def test_normal_public_effect_has_exact_native_submission_and_completion(kind, action, method, op, prefix):
    conn = EffectConn(kind); state = GameState(conn)
    result = asyncio.run(getattr(state, method)(196608))
    assert result.startswith(prefix)
    assert conn.lua.eval('#submissions') == 1
    assert conn.lua.eval('submissions[1].id') == 196608
    assert conn.lua.eval('submissions[1].op') == op
    assert state.pending_action_summary is None
    assert conn.lua.eval('Events.UnitRemovedFromMap.Count()') == (1 if kind == 'spread' else 0)
    assert conn.lua.eval('Events.UnitGreatPersonActivated.Count()') == 0
    assert conn.lua.eval('Events.UnitOperationStarted.Count()') == (1 if kind == 'spread' else 0)


@pytest.mark.parametrize('setup', [
    'u.charges=2', 'u.charges=0', 'u.individual=43', 'u.class=4', 'u.owner=1',
    'u.id=262144', 'u.x=20', 'u.kind=2',
])
def test_activation_event_requires_original_identity_position_and_actual_charge_delta(setup):
    conn = EffectConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute('applyEffect(30);' + setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('kind,method,setup', [
    ('great_person', 'activate_great_person', 'u.charges=0'),
    ('great_person', 'activate_great_person', 'u.individual=nil'),
    ('great_person', 'activate_great_person', 'Events.UnitGreatPersonActivated=nil'),
    ('great_person', 'activate_great_person', 'UnitManager.RequestCommand=nil'),
    ('prophet', 'activate_great_person', 'createdReligion=4'),
    ('prophet', 'activate_great_person', 'beliefs=nil'),
    ('prophet', 'activate_great_person', 'u.moves=0'),
    ('spread', 'spread_religion', 'u.spreads=0'),
    ('spread', 'spread_religion', 'u.religion=0'),
    ('spread', 'spread_religion', 'city.pressure=nil'),
    ('spread', 'spread_religion', 'u.moves=0'),
    ('spread', 'spread_religion', 'UnitManager.RequestOperation=nil'),
    ('spread', 'spread_religion', 'Events.UnitOperationStarted=nil'),
])
def test_missing_required_native_resource_or_observer_refuses_before_submission(kind, method, setup):
    conn = EffectConn(kind); state = GameState(conn); conn.lua.execute(setup)
    assert asyncio.run(getattr(state, method)(196608)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'targets=nil', 'targets={}', 'targets.modifiers={0}', 'targets.plots={999}',
    'UnitManager.GetOperationTargets=nil', 'city=nil',
    'targets.plots={300,300};targets.modifiers={1,1}',
])
def test_spread_never_guesses_an_unknown_or_ambiguous_adjacent_city(setup):
    conn = EffectConn('spread'); state = GameState(conn); conn.lua.execute(setup)
    assert asyncio.run(state.spread_religion(196608)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'units[196608]=nil;Events.UnitGreatPersonActivated.Fire(0,196608,3,42)',
    'units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,196608)',
    'units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,262144);Events.UnitGreatPersonActivated.Fire(0,196608,3,42)',
])
def test_last_charge_absence_needs_both_exact_activation_and_exact_removal_evidence(setup):
    conn = EffectConn(); state = GameState(conn); conn.lua.execute('u.charges=1;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.activate_great_person(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize("kind,mode", [
    ("launch_inquisition", "spread"), ("spread_religion", "great_person"),
    ("condemn_heretic", "prophet"), ("activate_great_person", "spread"),
])
def test_crossed_effect_receipt_cannot_confirm_other_operation(kind, mode):
    from civ_api import lua

    token = "a" * 32
    row = f"UNIT_EFFECT_CONFIRMED|{token}|{kind}|196608|{mode}|42|charges_remaining:1|city:0:65537 pressure:9->11"
    assert lua.parse_unit_effect_confirmation([row], kind, 196608, token) is None


@pytest.mark.parametrize("damage", ["bad_pressure", "contradiction"])
def test_damaged_spread_cannot_claim_native_pressure_increase(damage):
    from civ_api import lua

    token = "a" * 32
    row = f"UNIT_EFFECT_CONFIRMED|{token}|spread_religion|196608|spread|42|charges_remaining:1|city:0:65537 pressure:9->11"
    rows = [row.replace("9->11", "9->8")] if damage == "bad_pressure" else [row, f"UNIT_EFFECT_OBSERVED|{token}|CORE_BUSY"]
    assert lua.parse_unit_effect_confirmation(rows, "spread_religion", 196608, token) is None
