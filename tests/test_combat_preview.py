"""Independent native previews use real GameState/Lua and cannot submit attacks."""
import asyncio
import json

import pytest

from civ_api import server
from civ_api import GameState
from test_attack_mode_lua import AttackConn


class PreviewConn(AttackConn):
    def __init__(self):
        super().__init__()
        self.queries=[]
        self.lua.execute('''
unitInfo.RangedCombat=0;enemyHP=100
gold,resourceStock,queuedOrder,popupRequests=123,7,'original',0
UI.RequestPlayerOperation=function()popupRequests=popupRequests+1;error('write forbidden')end
UnitManager.RequestCommand=function()record_operation('command',{});error('write forbidden')end
''')

    async def execute_write(self, code):
        self.queries.append(code)
        return await super().execute_write(code)

    def facts(self):
        return self.lua.eval("table.concat({x,y,moves,attacks,unit:GetMaxDamage()-unit:GetDamage(),enemyHP,gold,resourceStock,queuedOrder,popupRequests},'|')")


def preview(conn,unit=1245192,x=19,y=16):
    state=GameState(conn)
    return json.loads(asyncio.run(state.get_combat_preview(unit,x,y))),state


@pytest.mark.parametrize('setup',[
    'PlayersVisibility[0].IsVisible=function()return false end',
    'PlayersVisibility[0].IsVisible=function()return nil end',
    'PlayersVisibility[0].IsVisible=function()error("unknown")end',
    'PlayersVisibility[0].IsUnitVisible=function()return false end;enemy.GetType=function()error("hidden read")end',
    'PlayersVisibility[0].IsUnitVisible=function()return nil end',
    'PlayersVisibility[0].IsUnitVisible=nil',
    'atPeace=true',
    'enemy.GetX=function()return 99 end',
    'unit.GetOwner=function()return 2 end',
    'unit.GetComponentID=function()return {player=2,id=1245192,type=0}end',
    'enemy.GetComponentID=function()return {player=2,id=5111813}end',
    "unitInfo.Domain='DOMAIN_AIR'",
    'CombatManager=nil',
    'unitInfo.Combat=0;unitInfo.RangedCombat=0',
    'Map.GetUnitsAt=function()return nil end',
])
def test_nonpublic_unbound_unsupported_or_peace_target_is_unknown_without_simulation(setup):
    conn=PreviewConn();conn.lua.execute(setup);before=conn.facts()
    result,state=preview(conn)
    assert result['status']=='unknown' and result['estimate'] is None
    assert 'damage_to_target' not in result and 'strength' not in result
    assert conn.operations==[] and conn.previews==[] and conn.facts()==before
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup,eligibility',[
    ('moves=0','current_turn_preflight_refused'),
    ('attacks=0','current_turn_preflight_refused'),
    ('allowed.move=false','current_turn_preflight_refused'),
    ('movedIntoZOC=true;UnitManager.GetReachableTargets=function()return {} end','current_turn_preflight_refused'),
    ('movedIntoZOC=true;UnitManager.GetReachableTargets=nil','unknown'),
    ('arrivalTurn=2','current_turn_preflight_refused'),
    ('UnitManager.CanStartOperation=function()return nil end','unknown'),
    ('UnitManager.GetMoveToPathEx=nil','unknown'),
    ('unitInfo.RangedCombat=40;allowed.range=false','current_turn_preflight_refused'),
    ('unitInfo.RangedCombat=40;UnitManager.CanStartOperation=function()return nil end','unknown'),
])
def test_preflight_refusal_and_unavailable_eligibility_are_distinct(setup,eligibility):
    conn=PreviewConn();conn.lua.execute(setup)
    result,state=preview(conn)
    assert result['status']=='unknown' and result['eligibility']==eligibility
    assert conn.operations==[] and conn.previews==[] and state.pending_action_summary is None


@pytest.mark.parametrize('setup',[
    'Game.GetCurrentGameTurn=function()return 114 end;error("unavailable")',
    'GameConfiguration.GetValue=function()return 123 end;return false',
])
def test_scope_change_in_eligibility_read_cannot_be_hidden_by_refusal_or_error(setup):
    conn=PreviewConn();conn.lua.execute('UnitManager.CanStartOperation=function()'+setup+' end')
    result,_=preview(conn)
    assert result['status']=='unknown' and result['eligibility']=='unknown'
    assert 'world or turn changed' in result['reason'] and conn.operations==[]


def unit_stack(conn, order):
    conn.lua.execute('''
civilian={};for k,v in pairs(enemy)do civilian[k]=v end
civilian.GetID=function()return 999 end
civilian.GetType=function()return 3 end
civilian.GetComponentID=function()return {player=2,id=999,type=0}end
GameInfo.Units[3]={UnitType='UNIT_SETTLER',Combat=0}
secondMilitary={};for k,v in pairs(enemy)do secondMilitary[k]=v end
secondMilitary.GetID=function()return 1000 end
secondMilitary.GetComponentID=function()return {player=2,id=1000,type=0}end
stack={''' + order + '''}
Map.GetUnitsAt=function()return {Units=function()
 local i=0;return function()i=i+1;return stack[i]end
end}end
''')


@pytest.mark.parametrize('order,change', [
    ('civilian,secondMilitary', 'secondMilitary.GetType=function()return 3 end'),
    ('enemy,secondMilitary,civilian', ''),
    ('civilian,secondMilitary,enemy', ''),
    ('civilian,enemy', 'GameInfo.Units[3]=nil'),
    ('civilian,enemy', 'GameInfo.Units[3].Combat=nil'),
    ('enemy,civilian', 'civilian.GetOwner=function()return 3 end'),
    ('enemy,civilian', 'PlayersVisibility[0].IsUnitVisible=function(_,other)return other==enemy end'),
])
def test_unresolved_stack_never_selects_a_combat_target(order, change):
    conn=PreviewConn();unit_stack(conn, order);conn.lua.execute(change)
    before=conn.facts();result,state=preview(conn)

    assert result['status']=='unknown' and result['estimate'] is None, result
    assert conn.previews==[] and conn.operations==[] and conn.facts()==before
    assert state.pending_action_summary is None


@pytest.mark.parametrize('args',[(True,19,16),(-1,19,16),(1245192,19,None),(1245192,19.5,16),(8,19,16)])
def test_invalid_or_reused_actor_identity_cannot_get_bound_estimate(args):
    conn=PreviewConn();result,_=preview(conn,*args)
    assert result['status']=='unknown' and conn.previews==[] and conn.operations==[]


@pytest.mark.parametrize("hp", [175, 0])
def test_original_city_center_component_is_bound_for_native_into_preview(hp):
    conn=PreviewConn();conn.lua.execute('''
GameInfo.Districts.DISTRICT_CITY_CENTER={Index=7};DefenseTypes={DISTRICT_GARRISON=0}
local district={GetType=function()return 7 end,GetComponentID=function()return {player=2,id=9,type=1}end,
 GetMaxDamage=function()return 200 end,GetDamage=function()return 200-cityHP end}
city={GetOwner=function()return 2 end,GetID=function()return 65539 end,GetX=function()return 19 end,GetY=function()return 16 end,
 GetDistricts=function()return {Members=function()local done=false;return function()if not done then done=true;return 1,district end end end}end}
CityManager.GetCityAt=function()return city end
Map.GetUnitsAt=function()return nil end
CombatManager.SimulateAttackInto=function(a,mode,tx,ty)
 assert(mode==nil and tx==19 and ty==16);record_preview('CityMelee')
 return {attacker={id=a,strength=42,modifier=1,damage=23},
  defender={id={player=2,id=9,type=1},strength=40,modifier=2,damage=31}}
end
''')
    conn.lua.globals().cityHP = hp
    result,state=preview(conn)
    assert result['status']=='estimated' and result['target']['kind']=='city'
    assert result['target']['id']==65539 and result['target']['hp']==hp
    assert result['target']['component']=={'player':2,'id':9,'type':1}
    assert conn.previews==['CityMelee'] and conn.operations==[] and state.pending_action_summary is None


STDIO_DRIVER = '''
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from test_combat_preview import PreviewConn
from civ_mcp import server
conn=PreviewConn();conn.is_connected=True
before=conn.facts()
def persist():
 Path(sys.argv[1]).write_text(json.dumps({'before':before,'after':conn.facts(),
  'operations':conn.operations,'previews':conn.previews,'queries':len(conn.queries),
  'pending':game.pending_action_summary,'popup_pending':game.popup_pending}))
async def disconnect():persist()
conn.disconnect=disconnect
server.GameConnection=lambda:conn
game=server.GameState(conn)
server.GameState=lambda connection:game
class Logger:
 async def log_tool_call(self,*args):persist()
server.GameLogger=Logger
server.runtime_directory=lambda:Path(sys.argv[1]).resolve().parent / "runtime-journal"
server.main()
'''


@pytest.mark.parametrize('shared',[False,True])
def test_named_preview_real_stdio_schema_dry_run_and_shared_owner_gate(tmp_path,shared):
    from io import StringIO
    from pathlib import Path
    import sys
    from mcp import StdioServerParameters
    from civ_api import serve
    from civ_api import Evidence
    project=Path(__file__).resolve().parents[1]
    driver=tmp_path/'driver.py';driver.write_text(STDIO_DRIVER)
    receipt=tmp_path/'receipt.json'
    pending_path=tmp_path/'shared-pending.json'
    if shared:pending_path.write_text('{"original":"held"}')
    evidence=Evidence(project,['combat-preview-stdio'],str(tmp_path/'evidence'))
    events=[];state={}
    command='unit combat-preview 1245192 19 16'
    status=asyncio.run(serve(evidence,state,offline=False,timeout=5,
        source=StringIO(command+' --dry-run\n'+command+'\npending\nquit --abandon\n'),emit=events.append,
        server=StdioServerParameters(command=sys.executable,args=[str(driver),str(receipt),str(project/'tests')],cwd=str(project)),
        shared_pending_path=pending_path if shared else None))
    engine=json.loads(receipt.read_text())
    dry=next(row for row in events if row['event']=='dry_run')
    assert dry['scope']=='schema_only' and dry['would_send'] is False
    assert dry['potentially_mutating'] is False and dry['pending_checked'] is False
    assert engine['before']==engine['after'] and engine['operations']==[] and engine['pending'] is None
    if shared:
        assert status=='BLOCKED' and engine['queries']==0 and engine['previews']==[]
        assert any(row.get('code')=='VERIFY_PENDING' for row in events)
        assert pending_path.read_text()=='{"original":"held"}'
    else:
        assert status=='PASS' and engine['queries']==2 and engine['previews']==['Melee']
        result=next(row for row in events if row['event']=='tool_result' and row['tool']=='get_combat_preview')
        text=next(item['text'] for item in result['result']['content'] if item['type']=='text')
        assert json.loads(text)['status']=='estimated' and state['tool_calls']==1


@pytest.mark.parametrize('change',[
    'enemy.GetID=function()return 999 end',
    'enemy.GetOwner=function()return 3 end',
    'enemyHP=51',
    'PlayersVisibility[0].IsUnitVisible=function()return false end',
    'PlayersVisibility[0].IsUnitVisible=function()return nil end',
    'x=99',
])
def test_native_refusal_cannot_hide_target_identity_hp_or_unit_visibility_change(change):
    conn=PreviewConn();conn.lua.execute('UnitManager.CanStartOperation=function()'+change+';return false end')
    result,state=preview(conn)
    assert result['status']=='unknown' and result['eligibility']=='unknown'
    assert conn.operations==[] and conn.previews==[] and state.pending_action_summary is None


@pytest.mark.parametrize('tamper',[
    lambda rows:[row for row in rows if row.startswith('COMBAT_PREVIEW_INELIGIBLE|')],
    lambda rows:rows+[rows[-1]],
    lambda rows:[row.replace('COMBAT_PREVIEW_INELIGIBLE|','COMBAT_PREVIEW_INELIGIBLE|wrong') for row in rows],
    lambda rows:[row.replace('|ATTACK_BLOCKED|','|UNRECOGNIZED|') for row in rows],
    lambda rows:[row.replace('|1245192|20|16|','|999|20|16|') for row in rows],
    lambda rows:[row.replace('|unit|2|5111813|19|16|','|unit|2|5111813|99|16|') for row in rows],
])
def test_native_refusal_requires_one_matching_binding_and_one_bound_known_reason(tamper):
    conn=PreviewConn();conn.lua.execute('allowed.move=false');execute=conn.execute_write
    async def altered(code):
        rows=await execute(code)
        lines=[line for row in rows for line in row.splitlines()]
        return tamper(lines) if any(row.startswith('COMBAT_PREVIEW_INELIGIBLE|') for row in lines) else rows
    conn.execute_write=altered
    result,state=preview(conn)
    assert result['status']=='unknown' and result['eligibility']=='unknown'
    assert conn.operations==[] and conn.previews==[] and state.pending_action_summary is None


def test_transport_hp_must_match_original_bound_target_hp():
    conn=PreviewConn();execute=conn.execute_write
    async def altered(code):
        rows=await execute(code)
        changed=[]
        for row in rows:
            for line in row.splitlines():
                if line.startswith('NATIVE_ESTIMATE|'):
                    fields=line.split('|');fields[7]='51';line='|'.join(fields)
                changed.append(line)
        return changed
    conn.execute_write=altered
    result,state=preview(conn)
    assert result['status']=='unknown' and result['estimate'] is None
    assert conn.operations==[] and state.pending_action_summary is None
