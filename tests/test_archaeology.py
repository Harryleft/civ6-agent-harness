"""Public archaeology operations execute Lua 5.1 against native API fixtures."""


from civ_api import patch_runtime


import asyncio


import pytest


from civ_api import server


from civ_api import GameState


from test_server import make_ctx


from test_unit_effect_confirmation import EffectConn


class ArchaeologyConn(EffectConn):
    async def execute_in_named_state(self, state, code):
        assert state == 'InGame'
        return await self.execute_write(code)

    def __init__(self):
        super().__init__()
        self.lua.execute('''
u.kind=7;extracting=false
homeID=city.id
u.GetArchaeologyHomeCity=function()return homeID end
u.GetGreatWorkIndex=function()return -1 end
GameInfo.Units[7]={UnitType='UNIT_ARCHAEOLOGIST'}
GameInfo.UnitOperations.UNITOPERATION_EXCAVATE={Hash=70}
GameInfo.Eras={[0]={EraType='ERA_ANCIENT'}}
artifact={ActingPlayerID=0,TargetPlayerID=1,ActingPlayerEra=0,Type=3}
u.GetArchaeology=function(self) return {
 GetUnit=function()return self end,
 GetHomeCityID=function()return self:GetArchaeologyHomeCity() end,
 GetHomeBuilding=function()return 20 end,
 GetGreatWorkIndex=function()return self:GetGreatWorkIndex() end,
 GetArtifactIndex=function()return extracting and self==u and 8 or -1 end,
 GetActivationHighlightPlots=function() return {300,301} end} end
local oldUnits=Players[0].GetUnits
Players[0].GetUnits=function()
 local t=oldUnits();t.GetNextExtractingArchaeologist=function() if extracting then return u end end;return t
end
Game.GetArtifactByIndex=function(i) assert(i==8);return artifact end
Events.GreatWorkCreated=event()
PlayerOperations={CHOOSE_ARTIFACT_PLAYER=71,PARAM_PLAYER_ONE='player'}
GameInfo.Buildings=setmetatable({[20]={Index=20}}, {__call=function()local done=false;return function()if not done then done=true;return {Index=20} end end end})
GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT=GameInfo.Buildings[20]
PlayersVisibility={[0]={IsRevealed=function(_,i) return i==300 end}}
GameInfo.GreatWorks={[5]={GreatWorkObjectType='GREATWORKOBJECT_ARTIFACT',EraType='ERA_ANCIENT'}}
city.owner=0;storedWork=-1;chosenPlayer=-1
city.GetBuildings=function() return {
 HasBuilding=function(_,b)return b==20 end,
 GetNumGreatWorkSlots=function()return 1 end,
 GetGreatWorkInSlot=function()return storedWork end,
 GetGreatWorkTypeFromIndex=function(_,index)assert(index==900);return 5 end} end
Players[0].GetCities=function()return {Members=function()return pairs({city})end,
 FindID=function(_,id)if city.id==id then return city end end}end
Game.GetGreatWorkPlayer=function(index)assert(index==900);return chosenPlayer end
function applyExcavation()
 Events.UnitOperationStarted.Fire(0,196608,70);extracting=true
end
function applyChoice()
 extracting=false;storedWork=900;chosenPlayer=selectedPlayer
 Events.GreatWorkCreated.Fire(0,196608,city.x,city.y,20,900)
 if consume then removeUnit() end
end
UnitManager.CanStartOperation=function(actor,op,unused,testVisible)
 assert(actor==u and op==70 and unused==nil and testVisible==false);return u.allowed
end
UnitManager.RequestOperation=function(actor,op,...)
 assert(actor==u and op==70 and select('#',...)==0)
 table.insert(submissions,{id=actor.id,op=op})
 if not deferred then applyExcavation() end
end
UI.RequestPlayerOperation=function(owner,op,params)
 assert(owner==0 and op==71 and (params.player==0 or params.player==1))
 table.insert(submissions,{id=u.id,op=op});selectedPlayer=params.player
 if not deferred then applyChoice() end
end
''')


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def test_single_native_choice_rejects_target_and_last_charge_removal_is_confirmable():
    conn = ArchaeologyConn(); state = GameState(conn)
    conn.lua.execute('extracting=true;artifact.Type=2;artifact.TargetPlayerID=-1;consume=true')
    assert 'target_player:-1' in asyncio.run(state.get_artifact_choices())
    assert 'REFUSED' in asyncio.run(state.choose_artifact(196608, 8, 1))
    assert asyncio.run(state.choose_artifact(196608, 8, 0)).startswith('ARTIFACT_CHOSEN|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'storedWork=-1', 'chosenPlayer=0', "GameInfo.GreatWorks[5].GreatWorkObjectType='GREATWORKOBJECT_WRITING'",
    "GameInfo.GreatWorks[5].EraType='ERA_CLASSICAL'", 'city.owner=1', 'extracting=true',
    '__civmcpArchaeology.work=nil',
])
def test_incomplete_or_wrong_native_artifact_evidence_remains_pending(change):
    conn = ArchaeologyConn(); state = GameState(conn)
    conn.lua.execute('extracting=true;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    conn.lua.execute('applyChoice();' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1
    assert 'session_deposits:0' in asyncio.run(state.get_artifact_choices())


@pytest.mark.parametrize('change,restore', [('u.id=262144', 'u.id=196608'), ('turn=42', 'turn=41'), ('seed=9', 'seed=719665280')])
def test_changed_scope_or_actor_stays_invalid_after_restoration(change, restore):
    conn = ArchaeologyConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute(restore + ';applyExcavation()')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.excavate_unit(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('kind', ['excavate', 'choose'])
@pytest.mark.parametrize('other', ['server_sleep', 'server_excavate_other', 'server_choice_changed',
                                  'server_choice_other_unit', 'server_city_focus', 'server_end_turn',
                                  'direct_skip', 'direct_choice_changed', 'direct_end_turn'])
def test_resolvable_lost_reply_cannot_be_confirmed_by_a_different_write(kind, other):
    conn = ArchaeologyConn(); state = GameState(conn); ctx = make_ctx(game=state)
    if kind == 'choose':
        conn.lua.execute('extracting=true')
    async def original():
        if kind == 'excavate':
            return await server.unit_action(ctx, 196608, 'excavate')
        return await server.choose_artifact(ctx, 196608, 8, 1)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(original())
    pending = state.pending_action_summary
    receipt = state._actions.pending
    # Both mutations have completed in the engine; only transport lost the reply.
    assert conn.lua.eval('extracting' if kind == 'excavate' else 'storedWork==900')
    async def different():
        if other == 'server_sleep':
            return await server.unit_action(ctx, 196608, 'sleep')
        if other == 'server_excavate_other':
            return await server.unit_action(ctx, 262144, 'excavate')
        if other == 'server_choice_changed':
            return await server.choose_artifact(ctx, 196608, 8, 0)
        if other == 'server_choice_other_unit':
            return await server.choose_artifact(ctx, 262144, 8, 1)
        if other == 'server_city_focus':
            return await server.set_city_focus(ctx, 65539, 'science')
        if other == 'server_end_turn':
            return await server.end_turn(ctx)
        if other == 'direct_end_turn':
            return await state.end_turn()
        if other == 'direct_skip':
            return await state.skip_unit(196608)
        return await state.choose_artifact(196608, 8, 0)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(different())
    assert state._actions.pending is receipt
    assert state.pending_action_summary == pending
    assert conn.lua.eval('#submissions') == 1
    assert asyncio.run(original()).startswith('EXCAVATED|' if kind == 'excavate' else 'ARTIFACT_CHOSEN|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', ['u.allowed=false', 'extracting=true'])
def test_excavation_rechecks_eligibility_and_no_choice_after_installing_observers(change):
    conn = ArchaeologyConn(); state = GameState(conn)
    conn.lua.execute('''local add=Events.GreatWorkCreated.Add
Events.GreatWorkCreated.Add=function(handler)add(handler);''' + change + ''' end''')
    assert 'REFUSED' in asyncio.run(state.excavate_unit(196608))
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize("kind,alter", [
    ("choose", lambda s: s.replace("|artifact:8|", "|artifact:18|")),
    ("choose", lambda s: s.replace("|player:1|", "|player:0|")),
    ("choose", lambda s: s.split("|slot:")[0]),
    ("choose", lambda s: s.replace("|work:900|", "|work:-1|")),
    ("excavate", lambda s: s.replace("|unit:196608|", "|unit:262144|")),
    ("excavate", lambda s: s.replace("|type:3|", "|type:bad|")),
    ("excavate", lambda s: s.replace("|target_player:1|", "|target_player:-1|")),
    ("excavate", lambda s: s.replace("|target_player:1|", "|target_player:64|")),
    ("excavate", lambda s: s + "\nARCHAEOLOGY_PENDING|SCOPE_OR_ACTOR_UNKNOWN"),
])
def test_damaged_confirmation_keeps_original_artifact_request_pending(kind, alter):
    class DamagedReceipt(ArchaeologyConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            return [item for row in rows for item in (
                alter(row).splitlines() if row.startswith("ARCHAEOLOGY_CONFIRMED|") else [row]
            )]

    conn = DamagedReceipt()
    state = GameState(conn)
    if kind == "choose":
        conn.lua.execute("extracting=true")
        action, args = state.choose_artifact, (196608, 8, 1)
    else:
        action, args = state.excavate_unit, (196608,)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(action(*args))
        assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize('kind', ['excavate', 'choose'])
@pytest.mark.parametrize('busy_value', ['true', 'nil', '"false"'])
def test_archaeology_confirmation_waits_for_known_idle_core_without_resubmitting(kind, busy_value):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true' + (';extracting=true' if kind == 'choose' else ''))
    action, args = ((state.excavate_unit, (196608,)) if kind == 'excavate'
                    else (state.choose_artifact, (196608, 8, 1)))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    conn.lua.execute(('applyExcavation()' if kind == 'excavate' else 'applyChoice()')
                     + ';UI.IsGameCoreBusy=function() return ' + busy_value + ' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1
    conn.lua.execute('UI.IsGameCoreBusy=function() return false end')
    assert asyncio.run(action(*args)).startswith('EXCAVATED|' if kind == 'excavate' else 'ARTIFACT_CHOSEN|')
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('kind,missing', [
    ('excavate', 'UnitManager.RequestOperation'),
    ('choose', 'UI.RequestPlayerOperation'),
])
def test_missing_archaeology_request_api_is_refused_before_submission(kind, missing):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute(missing + '=nil' + (';extracting=true' if kind == 'choose' else ''))
    result = asyncio.run(state.excavate_unit(196608) if kind == 'excavate'
                         else state.choose_artifact(196608, 8, 1))
    assert 'REFUSED' in result
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 0


def test_false_extractor_is_unknown_instead_of_no_artifact_choice():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''local base=Players[0].GetUnits
Players[0].GetUnits=function()
 local result=base();result.GetNextExtractingArchaeologist=function()return false end;return result
end''')
    result = asyncio.run(state.get_artifact_choices())
    assert 'ARTIFACT_CHOICES_UNKNOWN' in result
    assert 'NO_ARTIFACT_CHOICE' not in result
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('kind,missing', [
    ('excavate', 'UnitManager.RequestOperation'),
    ('choose', 'UI.RequestPlayerOperation'),
])
def test_request_api_disappearing_during_observer_installation_refuses_cleanly(kind, missing):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''local add=Events.GreatWorkCreated.Add
Events.GreatWorkCreated.Add=function(handler) add(handler);''' + missing + '=nil end'
                     + (';extracting=true' if kind == 'choose' else ''))
    result = asyncio.run(state.excavate_unit(196608) if kind == 'excavate'
                         else state.choose_artifact(196608, 8, 1))
    assert result.outcome['status'] == 'not_submitted'
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 0
    for name in ('GreatWorkCreated', 'UnitOperationStarted', 'UnitRemovedFromMap'):
        assert conn.lua.eval('Events.' + name + '.Count()') == 0


@pytest.mark.parametrize('kind', ['excavate', 'choose'])
def test_core_becoming_busy_during_result_readback_keeps_receipt_pending(kind):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true' + (';extracting=true' if kind == 'choose' else ''))
    action, args = ((state.excavate_unit, (196608,)) if kind == 'excavate'
                    else (state.choose_artifact, (196608, 8, 1)))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    conn.lua.execute(('applyExcavation()' if kind == 'excavate' else 'applyChoice()') + '''
local base=Players[0].GetUnits
Players[0].GetUnits=function()
 local result=base();local nextExtractor=result.GetNextExtractingArchaeologist
 result.GetNextExtractingArchaeologist=function(...)
  UI.IsGameCoreBusy=function()return true end;return nextExtractor(...)
 end;return result
end''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


def test_archaeologist_report_distinguishes_shared_museum_space_and_revealed_sites():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
local buildings=city:GetBuildings()
city.GetBuildings=function()return buildings end
buildings.GetNumGreatWorkSlots=function()return 6 end
buildings.GetGreatWorkInSlot=function(_,_,slot) return slot<4 and slot or -1 end
local getPlot=Map.GetPlotByIndex
Map.GetPlotByIndex=function(i)
 assert(i==300);local p=getPlot(i);p.GetIndex=function()return i end;return p
end''')
    report = asyncio.run(state.get_artifact_choices())
    assert 'NO_ARTIFACT_CHOICE' in report
    assert 'ARCHAEOLOGIST|unit:196608|home_city:65539|museum_free:2/6' in report
    assert '|can_excavate_here:true|revealed_highlights:20,17' in report
    assert 'charges:2' not in report
    conn.lua.execute('turn=42;extracting=true;u.GetGreatWorkIndex=function() return 905 end')
    report = asyncio.run(state.get_artifact_choices())
    assert 'ARTIFACT_CHOICE|unit:196608|artifact:8' in report
    assert '|carried_work:905|can_excavate_here:false' in report
    assert conn.lua.eval('#submissions') == 0


def test_unknown_museum_and_highlights_do_not_erase_a_pending_choice():
    conn = ArchaeologyConn()
    conn.lua.execute('extracting=true;homeID=0;PlayersVisibility=nil')
    report = asyncio.run(GameState(conn).get_artifact_choices())
    assert 'ARTIFACT_CHOICE|unit:196608|artifact:8' in report
    assert '|museum_free:unknown' in report and '|revealed_highlights:unknown' in report


@pytest.mark.parametrize('setup', ['storedWork=701', 'homeID=0', 'homeID=65540',
                                   'GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT=nil'])
def test_ordinary_choice_needs_available_home_museum(setup):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('extracting=true;' + setup)
    result = asyncio.run(state.choose_artifact(196608, 8, 1))
    assert result.outcome['status'] == 'not_submitted'
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 0
    if setup == 'storedWork=701':
        assert 'HOME_MUSEUM_FULL' in result
        assert 'museum_free:0/1' in asyncio.run(state.get_artifact_choices())


def test_choice_cannot_credit_another_owned_museum():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
extracting=true;homeID=65540
local home=setmetatable({id=homeID,x=22},{__index=city})
local b=city:GetBuildings()
b.GetGreatWorkInSlot=function()return -1 end
home.GetBuildings=function()return b end
Players[0].GetCities=function()return {Members=function()return pairs({city,home})end,
 FindID=function(_,id)if id==home.id then return home elseif id==city.id then return city end end}end''')
    for _ in range(2):
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('consume', [False, True])
def test_excavation_is_distinct_from_deposit_and_reports_observed_actor(consume):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.globals().consume = consume
    assert 'artifact selection still required' in asyncio.run(state.excavate_unit(196608))
    assert conn.lua.eval('storedWork') == -1
    result = asyncio.run(state.choose_artifact(196608, 8, 1))
    assert '|player:1|work:900|city:65539|building:20|slot:0' in result
    assert ('|unit_state:removed' if consume else '|unit_state:present') in result
    assert conn.lua.eval('#submissions') == 2


@pytest.mark.parametrize('work_type', ['GREATWORK_HERO_SYMBOL_ANANSI', 'GREATWORK_HERO_EPIC_ANANSI'])
def test_heroic_relic_only_accepts_acting_player_and_requires_a_symbol(work_type):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.globals().workType = work_type
    conn.lua.execute('''
extracting=true;artifact.Type=5;artifact.TargetPlayerID=-1
GameInfo.Buildings.BUILDING_MONUMENT=GameInfo.Buildings[20]
GameInfo.Buildings.BUILDING_MUSEUM_ARTIFACT=nil
GameInfo.GreatWorks[5]={GreatWorkObjectType='GREATWORKOBJECT_HERO',GreatWorkType=workType}
GameInfo.HeroClasses=function()
 local done=false;return function() if not done then done=true;return {ArtifactGreatWorkType='GREATWORK_HERO_SYMBOL_ANANSI'} end end
end
''')
    assert 'REFUSED' in asyncio.run(state.choose_artifact(196608, 8, 1))
    result = asyncio.run(state.choose_artifact(196608, 8, 0))
    assert conn.lua.eval('#submissions') == 1
    if work_type == 'GREATWORK_HERO_SYMBOL_ANANSI':
        assert result.startswith('HEROIC_SYMBOL_CHOSEN|unit:196608|artifact:8|player:0|work:900|')
        assert 'session_digs:0|session_deposits:1' in result
    else:
        assert 'OUTCOME_UNKNOWN' in result


@pytest.mark.parametrize('change', ['u.kind=1', 'units[196608]=nil', 'u.id=262144'])
def test_stale_extractor_cannot_offer_a_choice(change):
    conn = ArchaeologyConn()
    conn.lua.execute('extracting=true;' + change)
    result = asyncio.run(GameState(conn).get_artifact_choices())
    assert 'ARTIFACT_CHOICES_UNKNOWN' in result
    assert 'ARTIFACT_CHOICE|' not in result


@pytest.mark.parametrize('change', [
    'units[196608]=nil',
    'units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,262144)',
    'Events.UnitRemovedFromMap.Fire(0,196608)',
    'homeID=65540',
])
def test_deposit_needs_consistent_actor_or_exact_removal(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('extracting=true;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    conn.lua.execute('applyChoice();' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    assert conn.lua.eval('#submissions') == 1


def test_home_museum_filling_during_preparation_stops_before_choice():
    conn = ArchaeologyConn()
    conn.lua.execute('''extracting=true
local add=Events.GreatWorkCreated.Add
Events.GreatWorkCreated.Add=function(handler) add(handler);storedWork=700 end''')
    result = asyncio.run(GameState(conn).choose_artifact(196608, 8, 1))
    assert 'HOME_MUSEUM_FULL' in result
    assert conn.lua.eval('#submissions') == 0


def test_session_digs_and_deposits_follow_confirmed_receipts_not_museum_contents():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
local b=city:GetBuildings()
city.GetBuildings=function()return b end
works={[0]=700,[1]=-1,[2]=-1}
b.GetNumGreatWorkSlots=function()return 3 end
b.GetGreatWorkInSlot=function(_,_,slot)return works[slot] end
b.GetGreatWorkTypeFromIndex=function()return 5 end
Game.GetGreatWorkPlayer=function()return selectedPlayer end
nextArtifact=8
u.GetArchaeology=function()return {GetArtifactIndex=function()return nextArtifact end}end
Game.GetArtifactByIndex=function(i)assert(i==nextArtifact);return artifact end
function applyChoice()
 extracting=false
 local work=nextArtifact+900
 works[nextArtifact-7]=work
 Events.GreatWorkCreated.Fire(0,u.id,city.x,city.y,20,work)
 if consume then removeUnit() end
end
''')
    report = asyncio.run(state.get_artifact_choices())
    assert 'museum_free:2/3' in report
    assert 'session_digs:0|session_deposits:0|remaining_digs:unknown' in report
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.excavate_unit(196608))
    assert 'session_digs:0' in asyncio.run(state.get_artifact_choices())
    assert 'session_digs:1|session_deposits:0' in asyncio.run(state.confirm_pending_action())
    assert 'session_digs:1|session_deposits:0' in asyncio.run(state.get_artifact_choices())
    assert 'session_digs:1|session_deposits:1' in asyncio.run(state.choose_artifact(196608, 8, 0))
    conn.lua.execute('turn=42;nextArtifact=9;consume=true')
    report = asyncio.run(state.get_artifact_choices())
    assert 'museum_free:1/3' in report
    assert 'session_digs:1|session_deposits:1|remaining_digs:unknown' in report
    assert 'session_digs:2|session_deposits:1' in asyncio.run(state.excavate_unit(196608))
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 9, 1))
    result = asyncio.run(state.choose_artifact(196608, 9, 1))
    assert 'unit_state:removed|session_digs:2|session_deposits:2|remaining_digs:unknown' in result
    assert conn.lua.eval('#submissions') == 4


@pytest.mark.parametrize('change', [
    'turn=40', 'seed=123', 'u.id=262144;units={[262144]=u}', 'reset',
    'Game.GetLocalPlayer=function()return 1 end;Players[1]=Players[0];'
    'PlayerConfigurations[1]=PlayerConfigurations[0];u.owner=1;city.owner=1',
])
def test_session_history_does_not_cross_world_rewind_unit_generation_or_reset(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('extracting=true')
    result = asyncio.run(state.choose_artifact(196608, 8, 0))
    assert 'session_digs:0|session_deposits:1' in result
    if change == 'reset':
        state.reset_session()
    else:
        conn.lua.execute(change)
    report = asyncio.run(state.get_artifact_choices())
    assert 'museum_free:0/1' in report
    assert 'session_digs:0|session_deposits:0|remaining_digs:unknown' in report


def test_personal_status_separates_confirmed_dig_from_native_charge_fields():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('u.GetBuildCharges=function()return 0 end;u.GetActionCharges=function()return 4 end')
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 0))
    report = asyncio.run(state.get_unit_status(196608))
    data = report['data']
    assert data['build_charges'] == 0 and data['action_charges'] == 4
    assert data['session_digs'] == 1 and data['session_deposits'] == 0
    assert data['remaining_digs'] is None and 'remaining_digs' in report['unknown_fields']
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 2


def test_roster_cannot_attach_history_across_an_in_read_world_change():
    conn = ArchaeologyConn()
    state = GameState(conn)
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute('u.GetGreatWorkIndex=function()seed=123;return -1 end')
    report = asyncio.run(state.get_artifact_choices())
    assert 'ARTIFACT_CHOICES_UNKNOWN' in report and 'session_digs' not in report


@pytest.mark.parametrize('observed_turn,expected', [(40, 0), (41, 1), (42, 1)])
def test_identity_probe_observes_rewind_before_next_archaeology_read(observed_turn, expected):
    conn = ArchaeologyConn()
    state = GameState(conn)
    identity = asyncio.run(state.get_game_identity())
    assert 'session_digs:1' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute(f'turn={observed_turn};extracting=false')
    assert asyncio.run(state.get_game_identity()) == identity
    conn.lua.execute('turn=42')
    assert f'|session_digs:{expected}|' in asyncio.run(state.get_artifact_choices())


@pytest.mark.parametrize('kind', ['excavate', 'choose'])
@pytest.mark.parametrize('external', [True, False], ids=['later_external', 'during_request'])
def test_false_native_return_cannot_claim_an_archaeology_effect(kind, external):
    conn = ArchaeologyConn()
    state = GameState(conn)
    if kind == 'excavate':
        action, args = state.excavate_unit, (196608,)
        request, effect = 'UnitManager.RequestOperation', 'applyExcavation()'
    else:
        conn.lua.execute('extracting=true')
        action, args = state.choose_artifact, (196608, 8, 1)
        request, effect = 'UI.RequestPlayerOperation', 'applyChoice()'
    conn.lua.globals().deferred = external
    conn.lua.execute(f'''local original={request}
{request}=function(...) original(...);return false end''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    if external:
        conn.lua.execute(effect)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(action(*args))
    assert 'session_digs:0|session_deposits:0' in asyncio.run(state.get_artifact_choices())
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1


def test_two_archaeologists_share_capacity_but_only_the_extractor_gets_credit():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
u.GetGreatWorkIndex=function(self)return extracting and self==u and 900 or -1 end
peer=setmetatable({id=4915219},{__index=u})
units[peer.id]=peer
local buildings=city:GetBuildings()
city.GetBuildings=function()return buildings end
buildings.GetNumGreatWorkSlots=function()return 6 end
buildings.GetGreatWorkInSlot=function(_,_,slot)
 if slot<4 then return slot end
 return slot==4 and storedWork or -1
end
''')
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    report = asyncio.run(state.get_artifact_choices())
    assert report.count('|home_archaeologists:196608,4915219|') == 2
    assert report.count('conditional_digs:unknown|dig_capacity_basis:shared_unallocated') == 2
    assert report.count('|pending_reserved:1|museum_unreserved:1|') == 2
    for unit, digs, artifact, work in [(196608, 1, 8, 900), (4915219, 0, -1, -1)]:
        data = asyncio.run(state.get_unit_status(unit))['data']
        assert data['home_city'] == 65539 and data['home_archaeologists'] == [196608, 4915219]
        assert data['home_building'] == 20
        assert data['museum_free'] == 2 and data['museum_slots'] == 6
        assert data['pending_reserved'] == 1 and data['museum_unreserved'] == 1
        assert data['conditional_digs'] is None and data['dig_capacity_basis'] == 'shared_unallocated'
        assert data['artifact_index'] == artifact and data['carried_work'] == work
        assert data['session_digs'] == digs and data['remaining_digs'] is None
    assert 'ARTIFACT_CHOSEN|' in asyncio.run(state.choose_artifact(196608, 8, 1))
    for unit, deposits in [(196608, 1), (4915219, 0)]:
        data = asyncio.run(state.get_unit_status(unit))['data']
        assert data['museum_free'] == 1 and data['session_deposits'] == deposits
        assert data['pending_reserved'] == 0 and data['museum_unreserved'] == 1
        assert data['artifact_index'] == data['carried_work'] == -1
        assert data['remaining_digs'] is None
    conn.lua.execute('turn=42;peer.GetArchaeologyHomeCity=function()return 65540 end')
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['home_archaeologists'] == [196608] and data['conditional_digs'] == 1
    assert data['museum_unreserved'] == 1 and data['pending_reserved'] == 0
    assert data['remaining_digs'] is None
    assert conn.lua.eval('#submissions') == 2


def test_unreadable_peer_does_not_imply_sole_assignment_or_erase_museum_state():
    conn = ArchaeologyConn()
    state = GameState(conn)
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    conn.lua.execute('''
units[196609]=setmetatable({id=196609,GetArchaeologyHomeCity=function()return nil end},{__index=u})
storedWork=701
u.GetGreatWorkIndex=function()return 905 end
u.GetArchaeology=function()return nil end
''')
    report = asyncio.run(state.get_unit_status(196608))
    data = report['data']
    assert {'home_archaeologists', 'artifact_index', 'remaining_digs'} <= set(report['unknown_fields'])
    assert data['museum_free'] == 0 and data['museum_slots'] == 1
    assert data['carried_work'] == 905 and data['session_digs'] == 1
    assert '|home_archaeologists:unknown|' in asyncio.run(state.get_artifact_choices())
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'a.GetUnit=function()return setmetatable({id=262144},{__index=u}) end',
    'a.GetHomeCityID=function()return 65540 end',
    'a.GetHomeBuilding=function()return 21 end',
])
def test_conflicting_component_cannot_route_an_ordinary_artifact(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('extracting=true;a=u:GetArchaeology();u.GetArchaeology=function()return a end;' + change)
    assert asyncio.run(state.choose_artifact(196608, 8, 1)).outcome['status'] == 'not_submitted'
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['museum_free'] is None and data['home_archaeologists'] is None
    assert data['session_deposits'] == 0 and conn.lua.eval('#submissions') == 0


def test_disagreeing_carried_work_does_not_override_an_independent_artifact():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''extracting=true
local a=u:GetArchaeology()
a.GetGreatWorkIndex=function()return 906 end
u.GetArchaeology=function()return a end''')
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['carried_work'] is None and data['artifact_index'] == 8
    assert data['home_building'] == 20 and data['museum_free'] == 1
    assert 'carried_work:unknown' in asyncio.run(state.get_artifact_choices())
    assert asyncio.run(state.choose_artifact(196608, 8, 1)).outcome['status'] == 'not_submitted'
    assert conn.lua.eval('#submissions') == 0


def test_native_eligibility_is_independent_of_charges_and_lapses_on_pending_choice():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('u.GetBuildCharges=function()return 0 end;u.GetActionCharges=u.GetBuildCharges')
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['action_charges'] == data['build_charges'] == 0
    assert data['can_excavate_here'] is True and data['remaining_digs'] is None
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['can_excavate_here'] is False and data['artifact_index'] == 8
    assert data['session_digs'] == 1 and data['remaining_digs'] is None


def test_foreign_component_owner_cannot_supply_eligibility_or_receive_a_dig():
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''local a=u:GetArchaeology()
a.GetUnit=function()return setmetatable({owner=1},{__index=u}) end
u.GetArchaeology=function()return a end''')
    assert asyncio.run(state.excavate_unit(196608)).outcome['status'] == 'not_submitted'
    assert 'can_excavate_here:unknown' in asyncio.run(state.get_artifact_choices())
    assert 'can_excavate_here' in asyncio.run(state.get_unit_status(196608))['unknown_fields']
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('work,confirmed', [(900, True), (905, False)])
def test_only_the_carried_ordinary_work_can_confirm_a_deposit(work, confirmed):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute(f'extracting=true;consume=true;u.GetGreatWorkIndex=function()return {work} end')
    result = asyncio.run(state.choose_artifact(196608, 8, 1))
    if confirmed:
        assert 'unit_state:removed|session_digs:0|session_deposits:1' in result
    else:
        assert 'OUTCOME_UNKNOWN' in result
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.choose_artifact(196608, 8, 1))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('initial,expand,expected', [(3, False, 3), (3, True, 8), (6, False, 6)])
def test_solo_capacity_tracks_live_slots_pending_reservation_and_final_removal(initial, expand, expected):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
local b=city:GetBuildings()
city.GetBuildings=function()return b end
works={}
b.GetNumGreatWorkSlots=function()return capacity end
b.GetGreatWorkInSlot=function(_,_,slot)return works[slot] or -1 end
b.GetGreatWorkTypeFromIndex=function()return 5 end
Game.GetGreatWorkPlayer=function()return selectedPlayer end
u.GetGreatWorkIndex=function()return extracting and work or -1 end
function applyChoice()
 extracting=false;works[slot]=work
 Events.GreatWorkCreated.Fire(0,u.id,city.x,city.y,20,work)
 if consume then removeUnit() end
end''')
    capacity = initial
    for dig in range(expected):
        if expand and dig == 2:
            conn.lua.execute('works={}')
            capacity = 6
        slot = dig - 2 if expand and dig >= 2 else dig
        work = (65, 66, 70, 71, 72, 73, 74, 75)[dig]
        conn.lua.execute(f'turn={min(186+dig, 188)};capacity={capacity};slot={slot};work={work};'
                         'consume=slot==capacity-1;u.moves=math.max(0,2-slot)')
        data = asyncio.run(state.get_unit_status(196608))['data']
        assert data['can_excavate_here'] is True and data['moves'] == max(0, 2 - slot)
        assert data['session_digs'] == dig and data['remaining_digs'] is None
        assert data['conditional_digs'] == capacity - slot and data['pending_reserved'] == 0
        assert data['dig_capacity_basis'] == 'solo_ordinary_no_other_museum_changes'
        assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
        pending = asyncio.run(state.get_unit_status(196608))['data']
        assert pending['conditional_digs'] == capacity - slot - 1 and pending['pending_reserved'] == 1
        assert pending['museum_free'] == capacity - slot and pending['remaining_digs'] is None
        assert pending['museum_unreserved'] == pending['conditional_digs']
        choices = asyncio.run(state.get_artifact_choices())
        assert f'conditional_digs:{capacity-slot-1}|dig_capacity_basis:solo_ordinary_no_other_museum_changes|pending_reserved:1' in choices
        result = asyncio.run(state.choose_artifact(196608, 8, 1))
        assert f'|work:{work}|' in result and f'|slot:{slot}|' in result
        assert ('unit_state:removed' if dig == expected - 1 else 'unit_state:present') in result
    assert asyncio.run(state.get_artifact_choices()) == 'NO_ARTIFACT_CHOICE'
    report = asyncio.run(state.get_unit_status(196608))
    assert report['status'] == 'partial'
    data = report['data']
    assert data['unit_state'] == 'removed' and data['can_excavate_here'] is False
    assert data['session_digs'] == data['session_deposits'] == expected
    assert data['remaining_digs'] is None and 'remaining_digs' in report['unknown_fields']
    assert conn.lua.eval('#submissions') == 2 * expected


@pytest.mark.parametrize('change', [
    'turn=42', 'seed=123', 'busy=true', 'reset', 'addUnit(262144,true,0)',
    'Players[0].GetUnits=function()return {FindID=function()return u end}end',
])
def test_removed_status_requires_current_scope_and_both_absence_reads(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('extracting=true;consume=true')
    assert 'unit_state:removed' in asyncio.run(state.choose_artifact(196608, 8, 1))
    if change == 'reset':
        state.reset_session()
    else:
        conn.lua.execute(change)
    assert asyncio.run(state.get_unit_status(196608))['data'] is None


@pytest.mark.parametrize('change', [
    'extracting=true;artifact.Type=5', 'extracting=true;artifact.Type=6',
    'extracting=true;Game.GetArtifactByIndex=nil', 'u.GetGreatWorkIndex=function()return 900 end',
    'homeID=0', 'u.GetArchaeology=function()return nil end',
    'units[196609]=setmetatable({id=196609,GetArchaeologyHomeCity=function()return nil end},{__index=u})',
])
def test_no_conditional_dig_count_for_hero_unknown_or_inconsistent_observations(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute(change)
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['conditional_digs'] is None and data['pending_reserved'] is None
    assert 'conditional_digs:unknown' in asyncio.run(state.get_artifact_choices())
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('change,available', [
    ('', 0),
    ('artifact.Type=5', None),
    ('u.GetGreatWorkIndex=function()return 901 end', None),
    ('peer.GetArchaeology=function()return nil end', None),
])
def test_last_shared_slot_is_not_personal_credit_for_either_member(change, available):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
peer=setmetatable({id=196609},{__index=u})
units[peer.id]=peer
peer.GetGreatWorkIndex=function()return 900 end
local get=u.GetArchaeology
peer.GetArchaeology=function(self)
 local a=get(self)
 a.GetArtifactIndex=function()return 8 end
 return a
end
local roster=Players[0].GetUnits
Players[0].GetUnits=function()
 local units=roster()
 units.GetNextExtractingArchaeologist=function()return peer end
 return units
end
''' + change)
    for unit in (196608, 196609):
        data = asyncio.run(state.get_unit_status(unit))['data']
        assert data['museum_free'] == 1
        assert data['museum_unreserved'] == available
        assert data['pending_reserved'] == (1 if available == 0 else None)
        assert data['conditional_digs'] is None and data['remaining_digs'] is None
    assert conn.lua.eval('#submissions') == 0


@pytest.mark.parametrize('invalid_index', [-920, 72100817, 14])
def test_invalid_new_component_keeps_direct_owned_home_until_first_extraction_repairs_it(invalid_index):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.globals().invalidIndex = invalid_index
    conn.lua.execute('''
local native=u.GetArchaeology
local lookup=Game.GetArtifactByIndex
lookups=0
Game.GetArtifactByIndex=function(i)lookups=lookups+1;return lookup(i)end
units[196609]=setmetatable({id=196609,GetArchaeology=native},{__index=u})
u.GetArchaeology=function(self)
 local a=native(self)
 if not extracting and storedWork==-1 then
  a.GetHomeCityID=function()return 82 end
  a.GetHomeBuilding=function()return 73 end
  a.GetArtifactIndex=function()return invalidIndex end
  a.GetGreatWorkIndex=function()return 700 end
 end
 return a
end
''')
    choices = asyncio.run(state.get_artifact_choices())
    assert choices.count('|home_city:65539|museum_free:1/1|') == 2
    assert choices.count('|home_archaeologists:196608,196609|') == 2
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['home_city'] == 65539 and data['home_building'] == 20
    assert data['home_source'] == 'unit_city_museum' and data['can_excavate_here'] is True
    assert data['carried_work'] is None and data['artifact_index'] is None
    assert data['conditional_digs'] is None and data['museum_unreserved'] == 1
    assert choices.count('|pending_reserved:0|museum_unreserved:1|') == 2
    assert f'|artifact_index:{invalid_index}|' not in choices
    assert conn.lua.eval('lookups') == 0
    assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(196608))
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['home_source'] == 'component' and data['artifact_index'] == 8
    assert data['pending_reserved'] == 1 and data['museum_unreserved'] == 0
    assert 'ARTIFACT_CHOSEN|' in asyncio.run(state.choose_artifact(196608, 8, 1))


@pytest.mark.parametrize('change', [
    'a.GetUnit=function()return setmetatable({owner=1},{__index=u}) end',
    'city.owner=1', 'city.GetBuildings=function()return {HasBuilding=function()return false end}end',
    'homeID=65540', 'a.GetHomeCityID=function()return city.id end',
    'a.GetArtifactIndex=function()return -1 end',
    'local cities=Players[0].GetCities();Players[0].GetCities=function()return cities end;'
    'cities.FindID=function(_,id)return id==city.id and city or setmetatable({id=id},{__index=city}) end',
])
def test_direct_home_requires_valid_identity_museum_and_no_other_real_city(change):
    conn = ArchaeologyConn()
    conn.lua.execute('''
a=u:GetArchaeology()
u.GetArchaeology=function()return a end
a.GetHomeCityID=function()return 72 end
a.GetHomeBuilding=function()return 98 end
a.GetArtifactIndex=function()return -37 end
a.GetGreatWorkIndex=function()return 500 end
''' + change)
    data = asyncio.run(GameState(conn).get_unit_status(196608))['data']
    assert data['home_city'] is None and data['museum_free'] is None
    assert data['conditional_digs'] is None


def setup_last_slot_peer(conn):
    conn.lua.execute('''
extracting=true;consume=true
peer={}
for k,v in pairs(u) do peer[k]=v end
peer.id=196609;peer.x=21;units[peer.id]=peer
local original=applyChoice
function applyChoice()
 original()
 if not keepPeer then units[peer.id]=nil end
 if not noEvent then Events.UnitRemovedFromMap.Fire(0,peer.id) end
end
''')


def test_shared_final_deposit_confirms_both_removals_but_only_one_deposit():
    conn = ArchaeologyConn()
    state = GameState(conn)
    setup_last_slot_peer(conn)
    conn.lua.execute('''
extracting=false
local b=city:GetBuildings()
city.GetBuildings=function()return b end
works={}
b.GetNumGreatWorkSlots=function()return 6 end
b.GetGreatWorkInSlot=function(_,_,slot)return works[slot] or -1 end
b.GetGreatWorkTypeFromIndex=function()return 5 end
Game.GetGreatWorkPlayer=function()return selectedPlayer end
UnitManager.CanStartOperation=function()return true end
u.GetGreatWorkIndex=function(self)return extracting and self==u and 900+slot or -1 end
peer.GetGreatWorkIndex=u.GetGreatWorkIndex
function applyExcavation()
 Events.UnitOperationStarted.Fire(0,u.id,70);extracting=true
end
function applyChoice()
 extracting=false;works[slot]=900+slot
 Events.GreatWorkCreated.Fire(0,u.id,city.x,city.y,20,works[slot])
 if slot==5 then
  removeUnit()
  units[peer.id]=nil
  Events.UnitRemovedFromMap.Fire(0,peer.id)
 end
end''')
    for slot, unit in enumerate([196609] + [196608] * 5):
        conn.lua.execute(f'u=units[{unit}];slot={slot}')
        if slot == 5:
            assert asyncio.run(state.get_artifact_choices()).count('can_excavate_here:true') == 2
        assert 'EXCAVATED|' in asyncio.run(state.excavate_unit(unit))
        if slot == 5:
            choices = asyncio.run(state.get_artifact_choices())
            assert choices.count('can_excavate_here:false') == 2
            assert choices.count('museum_unreserved:0') == 2
            assert 'ARTIFACT_CHOICE_ALREADY_PENDING' in asyncio.run(state.excavate_unit(196609))
        result = asyncio.run(state.choose_artifact(unit, 8, 1))
        if slot < 5:
            assert 'unit_state:present' in result
    assert 'unit_state:removed|removed_peers:196609' in result
    assert asyncio.run(state.get_artifact_choices()) == 'NO_ARTIFACT_CHOICE'
    for unit, deposits in [(196608, 5), (196609, 1)]:
        data = asyncio.run(state.get_unit_status(unit))['data']
        assert data['unit_state'] == 'removed' and data['can_excavate_here'] is False
        assert data['session_deposits'] == data['session_digs'] == deposits
    assert conn.lua.eval('#submissions') == 12


@pytest.mark.parametrize('change', [
    'noEvent=true', 'keepPeer=true', 'peer.GetArchaeologyHomeCity=function()return 65540 end',
    'noEvent=true;local apply=applyChoice;applyChoice=function()apply();Events.UnitRemovedFromMap.Fire(1,peer.id) end',
    'local b=city:GetBuildings();city.GetBuildings=function()return b end;'
    'b.GetNumGreatWorkSlots=function()return storedWork==-1 and 1 or 2 end;'
    'b.GetGreatWorkInSlot=function(_,_,i)return i==0 and storedWork or 899 end',
    'peer.owner=1', 'peer.kind=1',
    'local get=UnitManager.GetUnit;UnitManager.GetUnit=function(o,i)if i~=1 then return get(o,i) end end',
    'local roster=Players[0].GetUnits;Players[0].GetUnits=function()local t=roster();'
    't.FindID=function(_,id)if id~=peer.id then return units[id] end end;return t end',
    'local b=city:GetBuildings();city.GetBuildings=function()return b end;'
    'b.GetNumGreatWorkSlots=function()return 2 end;'
    'b.GetGreatWorkInSlot=function(_,_,i)return i==0 and storedWork or -1 end',
    'local apply=applyChoice;applyChoice=function()apply();addUnit(262145,true,0) end',
    'local apply=applyChoice;applyChoice=function()apply();local roster=Players[0].GetUnits;'
    'Players[0].GetUnits=function()local t=roster();t.FindID=function(_,id)if id==peer.id then return peer end end;'
    'return t end end',
])
def test_unverified_peer_never_gets_removal_from_someone_elses_deposit(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    setup_last_slot_peer(conn)
    conn.lua.execute(change)
    result = asyncio.run(state.choose_artifact(196608, 8, 1))
    assert 'unit_state:removed' in result and 'removed_peers:' not in result
    data = asyncio.run(state.get_unit_status(196609))['data']
    assert data is None or data.get('unit_state') != 'removed'


@pytest.mark.parametrize('other_first', [True, False])
def test_broken_other_museum_member_cannot_erase_or_join_verified_peer_removal(other_first):
    conn = ArchaeologyConn()
    state = GameState(conn)
    setup_last_slot_peer(conn)
    conn.lua.globals().otherFirst = other_first
    conn.lua.execute('''
local otherCity=setmetatable({id=65540,x=22},{__index=city})
local b=city:GetBuildings()
b.GetGreatWorkInSlot=function()return -1 end
otherCity.GetBuildings=function()return b end
Players[0].GetCities=function()return {
 Members=function()return ipairs({city,otherCity})end,
 FindID=function(_,id)if id==city.id then return city elseif id==otherCity.id then return otherCity end end
} end
local other=setmetatable({id=196610},{__index=peer})
other.GetArchaeologyHomeCity=function()return otherCity.id end
other.GetArchaeology=function(self)
 local a=peer.GetArchaeology(self)
 a.GetHomeCityID=function()return 128 end
 a.GetHomeBuilding=function()return 128 end
 a.GetArtifactIndex=function()return -999 end
 return a
end
units[other.id]=other
local roster=Players[0].GetUnits
Players[0].GetUnits=function()
 local t=roster()
 t.Members=function()return ipairs(otherFirst and {u,other,peer} or {u,peer,other}) end
 return t
end
local apply=applyChoice
function applyChoice()
 apply()
 units[other.id]=nil
 Events.UnitRemovedFromMap.Fire(0,other.id)
end
''')
    result = asyncio.run(state.choose_artifact(196608, 8, 1))
    assert '|removed_peers:196609|' in result
    assert asyncio.run(state.get_unit_status(196609))['data']['unit_state'] == 'removed'
    assert asyncio.run(state.get_unit_status(196610))['data'] is None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('change', [
    'extracting=true', 'extracting=true;a.GetHomeBuilding=function()return 20 end',
    'extracting=true;a.GetHomeCityID=function()return city.id end',
    'u.GetGreatWorkIndex=function()return 70 end',
    'a.GetGreatWorkIndex=function()return -1 end', 'a.GetHomeBuilding=function()return 20 end',
    'local roster=Players[0].GetUnits;Players[0].GetUnits=function()local t=roster();'
    't.GetNextExtractingArchaeologist=nil;return t end',
])
def test_positive_garbage_index_never_reaches_lookup_or_authorizes_a_choice(change):
    conn = ArchaeologyConn()
    state = GameState(conn)
    conn.lua.execute('''
a=u:GetArchaeology()
u.GetArchaeology=function()return a end
a.GetHomeCityID=function()return 6000002 end
a.GetHomeBuilding=function()return 1 end
a.GetArtifactIndex=function()return 20199200 end
a.GetGreatWorkIndex=function()return 70 end
lookups=0
Game.GetArtifactByIndex=function()lookups=lookups+1;return artifact end
''' + change)
    choices = asyncio.run(state.get_artifact_choices())
    data = asyncio.run(state.get_unit_status(196608))['data']
    assert data['home_city'] is None and data['artifact_index'] is None
    assert data['museum_unreserved'] is None and '20199200' not in choices
    result = asyncio.run(state.choose_artifact(196608, 20199200, 1))
    assert result.outcome['status'] == 'not_submitted'
    assert conn.lua.eval('lookups') == conn.lua.eval('#submissions') == 0
