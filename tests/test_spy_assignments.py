"""Public spy assignment lifecycle with native API adapters and real Lua."""
from civ_api import patch_runtime
import asyncio
import pytest
from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class AssignmentConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitRemovedFromMap=event()}
u=units[196608];u.x=19;u.y=17;u.op=-1;u.finish=-1
u.name='LOC_CITIZEN_SUMERIA_MODERN_FEMALE_8';u.level=1
u.GetName=function(self) return self.name end
u.GetExperience=function(self) return {GetLevel=function() return self.level end} end
u.GetX=function(self) return self.x end;u.GetY=function(self) return self.y end
u.GetType=function() return 1 end
u.GetSpyOperation=function(self) return self.op end
u.GetSpyOperationEndTurn=function(self) return self.finish end
GameInfo.Units={[1]={UnitType='UNIT_SPY',Spy=true}}
local travel={Index=12,Hash=-1295211657,OperationType='UNITOPERATION_SPY_TRAVEL_NEW_CITY'}
local gain={Index=13,Hash=-311249027,OperationType='UNITOPERATION_SPY_GAIN_SOURCES'}
local funds={Index=14,Hash=574548564,OperationType='UNITOPERATION_SPY_SIPHON_FUNDS'}
local counter={Index=15,Hash=-2005926703,OperationType='UNITOPERATION_SPY_COUNTERSPY'}
local rocketry={Index=40,Hash=-1021949976,OperationType='UNITOPERATION_SPY_DISRUPT_ROCKETRY'}
GameInfo.UnitOperations=setmetatable({[12]=travel,[13]=gain,[14]=funds,[15]=counter,[40]=rocketry,
 UNITOPERATION_SPY_TRAVEL_NEW_CITY=travel,UNITOPERATION_SPY_GAIN_SOURCES=gain,
 UNITOPERATION_SPY_SIPHON_FUNDS=funds,UNITOPERATION_SPY_COUNTERSPY=counter,
 UNITOPERATION_SPY_DISRUPT_ROCKETRY=rocketry},
 {__call=function() return function() return nil end end})
UnitOperationTypes={PARAM_X='x',PARAM_Y='y',PARAM_X0='x',PARAM_Y0='y'}
UnitOperationResults={PLOTS='plots'}
city={id=65537,owner=1,x=10,y=10}
city.GetID=function(self) return self.id end;city.GetOwner=function(self) return self.owner end
city.GetX=function(self) return self.x end;city.GetY=function(self) return self.y end
plot={x=10,y=10,index=1010};district={x=11,y=10,index=1110}
for _,p in ipairs({plot,district}) do
 p.GetX=function(self) return self.x end;p.GetY=function(self) return self.y end
 p.GetIndex=function(self) return self.index end
end
Map={GetPlot=function(x,y) if x==10 and y==10 then return plot elseif x==11 and y==10 then return district end end,
 GetPlotByIndex=function(i) if i==1010 then return plot elseif i==1110 then return district end end}
Cities={GetPlotPurchaseCity=function(p) if p==plot or p==district then return city end end}
CityManager={GetCityAt=function(x,y) if x==10 and y==10 then return city end end}
UnitManager.CanStartOperation=function(unit,op,target,params,check)
 if op==-1295211657 then
  assert((target==plot or target==nil) and params.x==10 and params.y==10)
  return unit.allowed
 end
 assert(target==plot and params==false and check==true)
 return unit.allowed,{plots=op==-311249027 and {} or {1110}}
end
function applyAssignment(op,params)
 Events.UnitOperationStarted.Fire(0,u.id,op)
 if op==-1295211657 then u.op=12;u.x=-9999;u.y=-9999
 elseif op==-311249027 then u.op=13;u.x=params.x;u.y=params.y
 elseif op==574548564 then u.op=14;u.x=params.x;u.y=params.y
 elseif op==-1021949976 then u.op=40;u.x=params.x;u.y=params.y
 else u.op=15;u.x=params.x;u.y=params.y end
 u.finish=49
end
UnitManager.RequestOperation=function(unit,op,params)
 table.insert(submissions,{id=unit.id,op=op,x=params.x,y=params.y})
 if not deferred then applyAssignment(op,params) end
 if fail_request then error('native threw after assignment') end
end
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
unsafeReads=0
offmap={}
Players[0].GetID=function() return 0 end
Game.GetPlayers=function() return {Players[0]} end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end,
 FindID=function(_,id) return units[id] end} end
Players[1]={IsAlive=function()return true end,GetCities=function() return {Members=function()return ipairs(city.owner==1 and {city} or {})end}end}
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Players[0].GetCities=function()return {Members=function()return ipairs({})end}end
Players[0].GetDiplomacy=function() return {
 HasMet=function()return true end,
 GetNumSpiesCaptured=function() return 0 end,
 GetNumSpiesOffMap=function() return #offmap end,
 GetNthOffMapSpy=function(_,owner,index) assert(owner==0);return offmap[index+1] end,
 GetNextEscapingSpyID=function() unsafeReads=unsafeReads+1;error('unsafe getter') end} end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions');result=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False;raise OSError('assignment started; reply lost')
        return result


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


class OffMapAssignmentConn(AssignmentConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
travelFinish=49
function applyAssignment(op,params)
 local function remove()
  units[u.id]=nil
  if emitRemoved~=false then Events.UnitRemovedFromMap.Fire(removeOwner or 0,removeId or u.id) end
 end
 if removedFirst then remove() end
 if emitStarted~=false then Events.UnitOperationStarted.Fire(startOwner or 0,startId or u.id,startOperation or op,0) end
 if not removedFirst then remove() end
 offmap={{NameIndex=37,Name=u.name,Level=u.level,XLocation=params.x,YLocation=params.y,ReturnTurn=travelFinish}}
end
''')


def test_public_query_includes_own_offmap_travel_without_fabricating_actionable_unit_id():
    from civ_api import narrate_spies
    conn=OffMapAssignmentConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('''
units={}
offmap={{NameIndex=37,Name=u.name,Level=1,XLocation=10,YLocation=10,ReturnTurn=49}}
Locale={Lookup=function(value) return value end}
city.GetName=function() return 'Target City' end
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
''')
    spies=asyncio.run(state.get_spies())
    assert len(spies)==1
    spy=spies[0]
    assert spy.unit_id is None and spy.unit_index is None
    assert spy.status=='in_transit' and spy.return_turn==49
    assert (spy.x,spy.y)==(10,10) and spy.available_ops==[]
    text=narrate_spies(spies)
    assert 'in transit' in text and 'return_turn:49' in text
    assert 'id:0' not in text and 'spy_action' not in text
    assert conn.lua.eval('#submissions')==0 and conn.lua.eval('unsafeReads')==0


def test_observed_spy_generation_change_stays_invalid_after_original_id_returns():
    conn=OffMapAssignmentConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    conn.lua.execute('u.id=262144')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    conn.lua.execute('u.id=196608;applyAssignment(-1295211657,{x=10,y=10})')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('setup', [
    'emitStarted=false', 'startOwner=1', 'startId=262144', 'startOperation=-311249027',
    'emitRemoved=false', 'removeOwner=1', 'removeId=262144',
    'travelFinish=41', 'travelFinish=-1',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].Name="Other" end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].Level=2 end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].XLocation=11 end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].YLocation=11 end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].ReturnTurn=nil end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[1].NameIndex=nil end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap[2]=offmap[1] end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);offmap={} end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);units[u.id]=u end',
    'local apply=applyAssignment;applyAssignment=function(op,p) apply(op,p);Players[0].GetUnits=function() return {Members=function() return pairs(units) end,FindID=function() return u end} end end',
])
@pytest.mark.parametrize('removed_first', [False, True])
def test_absence_target_or_partial_offmap_facts_cannot_confirm_original_spy(setup, removed_first):
    conn=OffMapAssignmentConn();state=GameState(conn)
    conn.lua.execute(f'removedFirst={str(removed_first).lower()}')
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is not None


def test_existing_unrelated_offmap_roster_must_be_preserved_and_new_identity_unique():
    conn=OffMapAssignmentConn();state=GameState(conn)
    conn.lua.execute('''
offmap={{NameIndex=12,Name="Other",Level=2,XLocation=11,YLocation=10,ReturnTurn=50}}
local apply=applyAssignment
applyAssignment=function(op,p)
 local old=offmap[1];apply(op,p);offmap[2]=offmap[1];offmap[1]=old
end
''')
    assert asyncio.run(state.spy_travel(196608,10,10)).startswith('SPY_ASSIGNMENT_STARTED|')
    assert conn.lua.eval('#submissions')==1


class LostFirstOffMapProofConn(OffMapAssignmentConn):
    def __init__(self):
        super().__init__()
        self.drop_proof=True

    async def execute_write(self,code):
        rows=await super().execute_write(code)
        if self.drop_proof and any(row.startswith('SPY_ASSIGNMENT_CONFIRMED|') for row in rows):
            self.drop_proof=False
            raise OSError('first completed travel confirmation lost')
        return rows


@pytest.mark.parametrize('field,value', [
    ('Name','u.name'),('Level','1'),('XLocation','10'),('YLocation','10'),
    ('ReturnTurn','49'),('NameIndex','37'),
])
def test_lost_confirmation_unknown_bound_offmap_field_can_recover_without_resubmit(field,value):
    conn=LostFirstOffMapProofConn();state=GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    conn.lua.execute(f'offmap[1].{field}=nil')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_travel(196608,10,10))
    conn.lua.execute(f'offmap[1].{field}={value}')
    assert asyncio.run(state.spy_travel(196608,10,10)).startswith('SPY_ASSIGNMENT_STARTED|')
    assert state.pending_action_summary is None and conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('row', [
    '{NameIndex=37,Name="Spy",Level=1,XLocation=10,YLocation=10,ReturnTurn=-1}',
    '{NameIndex=37,Name="Spy",Level=1,XLocation=10,YLocation=10}',
])
def test_query_does_not_report_captured_or_unknown_rows_as_travelling(row):
    from civ_api import LuaError
    conn=OffMapAssignmentConn();state=GameState(conn)
    conn.lua.execute('''
units={}
Locale={Lookup=function(value) return value end}
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
offmap={'''+row+'''}
''')
    if 'ReturnTurn=-1' in row:
        assert asyncio.run(state.get_spies())==[]
    else:
        with pytest.raises(LuaError,match='off-map spy roster is unknown'):
            asyncio.run(state.get_spies())
    assert conn.lua.eval('#submissions')==0


def test_t233_own_counterspy_assignment_state_confirms_without_matching_started_event():
    conn=AssignmentConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('u.x=10;u.y=10;city.owner=0;Events.UnitOperationStarted.Fire=function() end')
    result=asyncio.run(server.spy_action(ctx,196608,'COUNTERSPY',11,10))
    assert result.startswith('SPY_ASSIGNMENT_STARTED|spy:196608|COUNTERSPY|target:11,10|city:0,65537|end_turn:49')
    assert 'confirmation:native_assignment|start_event:unobserved' in result
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'u.op=-1', 'u.op=13', 'u.finish=41', 'u.finish=nil', 'u.x=10;u.y=10',
    'city.owner=1', 'u.id=262144', '__civmcpSpyAssignment.returned=false',
])
def test_counterspy_state_proof_needs_exact_started_assignment_even_without_event(change):
    conn=AssignmentConn();state=GameState(conn)
    conn.lua.execute('u.x=10;u.y=10;city.owner=0;Events.UnitOperationStarted.Fire=function() end;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_mission(196608,'COUNTERSPY',11,10))
    conn.lua.execute('applyAssignment(-2005926703,{x=11,y=10});'+change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spy_mission(196608,'COUNTERSPY',11,10))
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is not None


def test_travel_already_at_destination_is_noop_without_an_assignment():
    conn=AssignmentConn();state=GameState(conn);conn.lua.execute('u.x=10;u.y=10;u.allowed=false')
    result=asyncio.run(state.spy_travel(196608,10,10))
    assert result.startswith('SPY_ALREADY_AT_DESTINATION|')
    assert result.outcome["data"]["submitted"] is False
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


def test_public_spy_query_reports_active_native_operation_when_table_iterator_is_empty():
    conn=AssignmentConn();state=GameState(conn)
    conn.lua.execute('''
u.x=10;u.y=10;u.op=13;u.finish=49
u.GetName=function() return 'Spy' end;u.GetExperience=function() return nil end
city.GetName=function() return 'Target City' end
Locale={Lookup=function(v) return v end}
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
''')
    spies=asyncio.run(state.get_spies())
    assert spies[0].unit_id==196608
    assert spies[0].current_mission=='GAIN_SOURCES'
    assert spies[0].status=='on_mission'
    assert conn.lua.eval('unsafeReads')==0
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('result',['nil','{}','{plots={}}'])
def test_counterspy_requires_district_offered_by_native_chooser(result):
    conn=AssignmentConn();state=GameState(conn)
    conn.lua.execute('city.owner=0;u.x=10;u.y=10;UnitManager.CanStartOperation=function() return true,' + result + ' end')
    assert 'COUNTERSPY_TARGET_UNAVAILABLE' in asyncio.run(state.spy_mission(196608,'COUNTERSPY',10,10))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('mission,owner,x',[('COUNTERSPY',1,11),('SIPHON_FUNDS',0,11)])
def test_counterspy_and_offensive_missions_follow_city_ownership(mission,owner,x):
    conn=AssignmentConn();state=GameState(conn)
    conn.lua.execute(f'city.owner={owner};u.x=10;u.y=10')
    assert 'MISSION_CITY_OWNER_MISMATCH' in asyncio.run(state.spy_mission(196608,mission,x,10))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('mission',['LISTENING_POST','FOMENT_UNREST','BREACH_DAM','ZOMBIFY'])
def test_native_ruleset_spy_mission_reaches_selected_plot(mission):
    conn=AssignmentConn();state=GameState(conn)
    conn.lua.execute(f"""
local key='UNITOPERATION_SPY_{mission}'
GameInfo.UnitOperations[key]={{Index=16,Hash=360,OperationType=key}}
GameInfo.UnitOperations[16]=GameInfo.UnitOperations[key]
u.x=10;u.y=10
function applyAssignment(op,params)
 assert(op==360);u.op=16;u.finish=49;u.x=params.x;u.y=params.y
 Events.UnitOperationStarted.Fire(0,u.id,op)
end
""")
    result=asyncio.run(state.spy_mission(196608,mission,11,10))
    assert result.startswith(f'SPY_ASSIGNMENT_STARTED|spy:196608|{mission}|target:11,10|')
    assert conn.lua.eval('#submissions')==1


def _prepare_roster(conn):
    conn.lua.execute("""
u.x=11;u.y=10
city.GetName=function() return 'Target City' end
Locale={Lookup=function(v) return v end}
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
""")


def test_spy_roster_uses_station_city_even_when_spy_stands_on_its_district():
    conn=AssignmentConn();_prepare_roster(conn)
    spy,=asyncio.run(GameState(conn).get_spies())
    assert spy.city_name=='Target City' and spy.city_owner==1
    assert 'SIPHON_FUNDS' in spy.available_ops
    assert 'COUNTERSPY' not in spy.available_ops


def test_spy_roster_does_not_offer_missions_to_an_already_assigned_spy():
    conn=AssignmentConn();_prepare_roster(conn)
    conn.lua.execute('u.op=13;UnitManager.CanStartOperation=function() return true end')
    spy,=asyncio.run(GameState(conn).get_spies())
    assert spy.status=='on_mission' and spy.available_ops==[]


def test_spy_roster_reports_unknown_on_failed_entity_read_without_a_phantom_unit():
    from civ_api import LuaError
    conn=AssignmentConn();_prepare_roster(conn)
    conn.lua.execute('u.GetMovesRemaining=function() error("unreadable moves") end')
    with pytest.raises(LuaError,match='On-map spy roster'):
        asyncio.run(GameState(conn).get_spies())


def test_idle_spy_in_city_center_uses_native_mission_eligibility_arguments():
    conn=AssignmentConn();_prepare_roster(conn);conn.lua.execute('u.x=10;u.y=10')
    spy,=asyncio.run(GameState(conn).get_spies())
    assert 'SIPHON_FUNDS' in spy.available_ops
    assert 'GAIN_SOURCES' in spy.available_ops


@pytest.mark.parametrize('met, revealed, eligible', [
    (True, True, True), (True, False, False), (False, True, False),
])
def test_spy_roster_checks_travel_with_visible_destination_and_coordinates(met, revealed, eligible):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
local d=Players[0]:GetDiplomacy()
d.HasMet=function(_,id) return id==1 and %s end
Players[0].GetDiplomacy=function() return d end
Players[0].GetCities=function() return {Members=function()return ipairs({})end} end
Players[1]={IsAlive=function()return true end,
 GetCities=function()return {Members=function()return ipairs({city})end}end}
PlayersVisibility={[0]={IsRevealed=function()return %s end}}
u.x=19;u.y=17
travelChecks=0
UnitManager.CanStartOperation=function(_,op,target,params)
 if op~=-1295211657 or target==nil then return false end
 travelChecks=travelChecks+1
 return target==plot and params.x==10 and params.y==10
end
""" % (str(met).lower(), str(revealed).lower()))
    spy, = asyncio.run(GameState(conn).get_spies())
    assert ('TRAVEL' in spy.available_ops) is eligible
    assert spy.mission_targets.get("TRAVEL", []) == ([[10, 10]] if eligible else [])
    assert conn.lua.eval('travelChecks') == int(eligible)
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize("at_destination", [True, False])
def test_spy_travel_to_own_city_excludes_the_current_station(at_destination):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
city.owner=0
Players[0].GetCities=function()return {Members=function()return ipairs({city})end}end
""")
    if not at_destination:
        conn.lua.execute("u.x=19;u.y=17")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert ('TRAVEL' in spy.available_ops) is not at_destination


@pytest.mark.parametrize("operation, expected", [
    ("u.op=13", "mission: GAIN_SOURCES"),
    ('u.GetSpyOperation=function() error("unreadable") end', "mission: unknown"),
])
def test_spy_actions_require_a_confirmed_idle_spy(operation, expected):
    from civ_api import narrate_spies
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute(operation)
    text = narrate_spies(asyncio.run(GameState(conn).get_spies()))
    assert expected in text
    assert "spy_action(" not in text
    if "unknown" in expected:
        assert "ops: unknown" in text


def test_spy_eligibility_failure_preserves_confirmed_missions_and_unknown_actions():
    from civ_api import narrate_spies
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(unit,op,...)
 if op==-311249027 then error("eligibility read failed") end
 return check(unit,op,...)
end
""")
    text = narrate_spies(asyncio.run(GameState(conn).get_spies()))
    assert "SIPHON_FUNDS" in text
    assert "eligibility unknown: GAIN_SOURCES" in text
    assert "Travel: spy_action" not in text


@pytest.mark.parametrize("met", [True, False, 0, "false"])
def test_captive_spies_in_both_directions_are_separate_from_commandable_units(met):
    from civ_api import narrate_spies

    conn = AssignmentConn()
    conn.lua.execute("""
units={}
Locale={Lookup=function(text) return text end}
EndTurnBlockingTypes={ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE=7}
NotificationManager={GetList=function() return {} end}
local ours=Players[0]:GetDiplomacy()
ours.HasMet=function(_,id) return id==1 and met end
ours.GetNumSpiesCaptured=function() return 1 end
ours.GetNthCapturedSpy=function(_,holder,index)
 assert(holder==0 and index==0)
 return {OwningPlayer=1,Name='Andrei',NameIndex=20,Level=1}
end
Players[0].GetDiplomacy=function() return ours end
Players[0].GetID=function() return 0 end
local rival={GetID=function() return 1 end,IsMajor=function() return true end,
 GetDiplomacy=function() return {
 GetNumSpiesCaptured=function() return 2 end,
 GetNthCapturedSpy=function(_,id,i)
  assert(id==1)
  if i==1 then return {OwningPlayer=2,Name='Unrelated',NameIndex=11,Level=1} end
  return {OwningPlayer=0,Name='Agent',NameIndex=20,Level=2}
 end} end}
Game.GetPlayers=function() return {Players[0],rival} end
""")
    conn.lua.globals().met = met
    spies = asyncio.run(GameState(conn).get_spies())
    report = narrate_spies(spies)
    assert 'Held by us: Andrei' in report
    assert ('Our spy held by player 1: Agent' in report) is (met is True)
    assert 'Unrelated' not in report and 'spy_action' not in report and 'id:' not in report
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize("field,bad", [
    (4, "262144"), (4, "0"), (5, "0,65537"), (5, "63,65537"), (5, "1,NaN"),
    (6, "11,10"), (7, "41"), (7, "0"), (8, "SPY_ALREADY_AT_DESTINATION"),
    (None, "ERR:SPY_ASSIGNMENT_REFUSED|NO"), (None, "SPY_ASSIGNMENT_OBSERVED|stale|UNKNOWN"),
])
def test_spy_receipt_cannot_rewrite_the_original_order(field, bad):
    class Corrupt(AssignmentConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            for i, line in enumerate(rows):
                if not line.startswith("SPY_ASSIGNMENT_CONFIRMED|"):
                    continue
                if field is None:
                    rows.append(bad)
                else:
                    fields = line.split("|")
                    fields[field] = bad
                    rows[i] = "|".join(fields)
            return rows

    conn = Corrupt()
    conn.lua.execute("u.x=10;u.y=10")
    state = GameState(conn)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(state.spy_mission(196608, "GAIN_SOURCES", 10, 10))
    assert state.pending_action_summary and conn.lua.eval("#submissions")==1


def test_native_spy_refusal_with_coincident_start_remains_unresolved():
    conn = AssignmentConn()
    conn.lua.execute("""
u.x=10;u.y=10
local apply=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...) apply(...);return false end
""")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.spy_mission(196608, "GAIN_SOURCES", 10, 10))
    assert state.pending_action_summary and conn.lua.eval("#submissions")==1


@pytest.mark.parametrize("change", ["u.op=13", "u.x=19;u.y=17", "busy=true"])
def test_spy_state_lost_while_arming_observers_aborts_before_entry(change):
    conn = AssignmentConn()
    conn.lua.execute("""
u.x=10;u.y=10
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(f) add(f);""" + change + " end")
    state = GameState(conn)
    assert "SPY_ASSIGNMENT_REFUSED" in asyncio.run(state.spy_mission(196608, "GAIN_SOURCES", 10, 10))
    assert state.pending_action_summary is None and conn.lua.eval("#submissions")==0


@pytest.mark.parametrize('op,owner,expected', [
    ('SIPHON_FUNDS', 1, (11, 10)), ('GAIN_SOURCES', 1, (10, 10)), ('COUNTERSPY', 0, (11, 10)),
])
def test_roster_gives_an_actionable_plot_without_a_failed_write(op, owner, expected):
    from civ_api import narrate_spies
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute(f"city.owner={owner}")
    state = GameState(conn)
    spy, = asyncio.run(state.get_spies())
    assert f"{op} ({expected[0]},{expected[1]})" in narrate_spies([spy])
    assert conn.lua.eval("#submissions") == 0
    target, = spy.mission_targets[op]
    assert tuple(target) == expected
    result = asyncio.run(state.spy_mission(spy.unit_id, op, *target))
    assert result.startswith("SPY_ASSIGNMENT_STARTED|") and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("plots", ["{1110,9999}", "{[2]=1110}", "{1110,1110}", "{false}"])
def test_unknown_mission_plot_does_not_publish_partial_targets(plots):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(unit,op,...)
 if op==574548564 then return true,{plots=""" + plots + """} end
 return check(unit,op,...)
end
""")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert "SIPHON_FUNDS" in spy.unknown_ops and "SIPHON_FUNDS" not in spy.mission_targets
    assert spy.mission_targets["GAIN_SOURCES"] == [[10, 10]]


@pytest.mark.parametrize("getters, rank, xp", [
    ("nil", None, None),
    ("{GetLevel=function()return 2 end}", 2, None),
    ("{GetLevel=function()error('unknown')end,GetExperiencePoints=function()return 15 end}", None, 15),
    ("{GetLevel=function()return 1 end,GetExperiencePoints=function()return 0 end}", 1, 0),
])
def test_missing_spy_progress_is_not_a_new_recruit(getters, rank, xp):
    from civ_api import narrate_spies
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("u.GetExperience=function()return " + getters + " end")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert (spy.rank, spy.xp) == (rank, xp)
    text = narrate_spies([spy])
    assert ("[Recruit]" in text) == (rank == 1)
    assert ("xp:unknown" in text) == (xp is None)
    assert "None" not in text


@pytest.mark.parametrize("change", [
    "PlayersVisibility[0].IsRevealed=function()return false end",
    "Players[1].IsAlive=function()return false end",
    "local d=Players[0]:GetDiplomacy();d.HasMet=function()return false end;Players[0].GetDiplomacy=function()return d end",
    "city.owner=63",
    "u.x=11;u.y=10",  # Station district, destination is its own city center.
])
def test_travel_cannot_bypass_roster_restrictions(change):
    conn = AssignmentConn()
    conn.lua.execute(change)
    state = GameState(conn)
    assert "SPY_ASSIGNMENT_REFUSED" in asyncio.run(state.spy_travel(196608, 10, 10))
    assert not state.pending_action_summary and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("answer", ["nil", "0", "error('unavailable')"])
def test_indeterminate_travel_is_not_a_known_refusal(answer):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("u.x=19;u.y=17;UnitManager.CanStartOperation=function()return " + answer + " end")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert "TRAVEL" in spy.unknown_ops and "TRAVEL" not in spy.available_ops


@pytest.mark.parametrize("plots", ["{1110,1110}", "{1110,9999}", "{1110,1010}"])
def test_assignment_checks_the_whole_native_target_set(plots):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
UnitManager.CanStartOperation=function()return true,{plots=""" + plots + """} end
if """ + str(plots == "{1110,1010}").lower() + """ then plot.index=1110 end
""")
    state = GameState(conn)
    assert "SPY_ASSIGNMENT_REFUSED" in asyncio.run(state.spy_mission(196608, "SIPHON_FUNDS", 11, 10))
    assert not state.pending_action_summary and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("travel", [False, True])
def test_lost_eligibility_during_registration_is_not_submitted(travel):
    conn = AssignmentConn()
    if not travel:
        _prepare_roster(conn)
    conn.lua.execute("""
local add=Events.UnitOperationStarted.Add
Events.UnitOperationStarted.Add=function(f) add(f);u.allowed=false end
""")
    state = GameState(conn)
    action = state.spy_travel(196608, 10, 10) if travel else state.spy_mission(196608, "SIPHON_FUNDS", 11, 10)
    assert "SPY_ASSIGNMENT_REFUSED" in asyncio.run(action)
    assert not state.pending_action_summary and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("finish,expected", [
    ("49", 49), ("-1", None), ("nil", None), ("true", None), ("42.5", None),
    ("error('unknown')", None),
])
def test_active_mission_has_independent_native_end_turn(finish, expected):
    from civ_api import narrate_spies
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("u.op=13;u.GetSpyOperationEndTurn=function()return " + finish + " end")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert spy.status == "on_mission" and spy.mission_end_turn == expected
    assert spy.return_turn is None and not spy.available_ops
    assert f"mission_end_turn:{expected if expected is not None else 'unknown'}" in narrate_spies([spy])


@pytest.mark.parametrize("change", [
    "u.op=13.5", "u.op=99", "u.op=true", "u.op='13'",
    "u.op=13;GameInfo.UnitOperations[13].OperationType='UNITOPERATION_MOVE_TO'",
    "u.op=13;GameInfo.UnitOperations[13].Index=14",
])
def test_unknown_operation_never_becomes_an_identified_active_mission(change):
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute(change)
    spy, = asyncio.run(GameState(conn).get_spies())
    assert spy.status == "unknown" and spy.current_mission == "none" and not spy.available_ops


@pytest.mark.parametrize("players", [
    "{[1]=Players[0],[3]=Players[0]}", "{}", "{Players[0],Players[0]}",
])
def test_incomplete_holder_roster_cannot_certify_zero_prisoners(players):
    from civ_api import LuaError
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
Players[0].GetID=function()return 0 end
local d=Players[0]:GetDiplomacy()
d.GetNumSpiesCaptured=function()return 0 end
Players[0].GetDiplomacy=function()return d end
Game.GetPlayers=function()return """ + players + " end")
    with pytest.raises(LuaError, match="aptive"):
        asyncio.run(GameState(conn).get_spies())


def test_missing_holder_api_does_not_certify_no_prisoners():
    from civ_api import LuaError
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("Game.GetPlayers=nil")
    with pytest.raises(LuaError, match="aptive"):
        asyncio.run(GameState(conn).get_spies())


@pytest.mark.parametrize("fault", [
    "GameInfo.Units[1]=nil",
    "GameInfo.Units[1].UnitType=nil",
    "u.GetOwner=function()return 1 end",
])
def test_public_spy_census_cannot_hide_or_borrow_a_unit(fault):
    from civ_api import LuaError
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute(fault)
    with pytest.raises(LuaError, match="On-map"):
        asyncio.run(GameState(conn).get_spies())


@pytest.mark.parametrize("fault", [
    "Players[1].IsMajor=function()return nil end",
    "rival.GetNthCapturedSpy=function()return {Name='Agent',NameIndex=20,Level=2} end",
])
def test_unknown_holder_or_prisoner_cannot_certify_empty_custody(fault):
    from civ_api import LuaError
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("""
local ours=Players[0]:GetDiplomacy()
local rival={GetNumSpiesCaptured=function()return 1 end,
             GetNthCapturedSpy=function()return {OwningPlayer=2} end}
Players[0].GetDiplomacy=function()return ours end
Players[1].GetDiplomacy=function()return rival end
Players[1].GetID=function()return 1 end
Players[1].IsMajor=function()return true end
Game.GetPlayers=function()return {Players[0],Players[1]} end
""" + fault)
    with pytest.raises(LuaError, match="aptive"):
        asyncio.run(GameState(conn).get_spies())


def test_idle_spy_cannot_offer_an_operation_under_a_different_name():
    conn = AssignmentConn()
    _prepare_roster(conn)
    conn.lua.execute("GameInfo.UnitOperations[14].OperationType='UNITOPERATION_SPY_GAIN_SOURCES'")
    spy, = asyncio.run(GameState(conn).get_spies())
    assert "SIPHON_FUNDS" in spy.unknown_ops and "SIPHON_FUNDS" not in spy.available_ops
    assert "SIPHON_FUNDS" not in spy.mission_targets


@pytest.mark.parametrize("order", [("SPY_GAIN_SOURCES", 10, 10), ("TRAVEL", -1, -1)])
def test_invalid_spy_order_is_known_not_submitted(order):
    conn = AssignmentConn()
    state = GameState(conn)
    answer = asyncio.run(state.spy_mission(196608, *order))
    assert "INVALID_SPY_ASSIGNMENT" in answer
    assert not state.pending_action_summary and conn.lua.eval("#submissions") == 0
    assert answer.outcome["status"] == "not_submitted"
    assert answer.outcome["data"]["submitted"] is False
