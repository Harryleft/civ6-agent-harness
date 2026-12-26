"""Native UI choices and current command eligibility, with an isolated Lua engine."""
import asyncio
import json
import math

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import narrate, server
from civ_api import GameState
from civ_api import unit_promotions


class PromotionReadConn:
    def __init__(self, patch=""):
        self.lua = LuaRuntime()
        self.rows = []
        self.queries = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
turn,seed,owner,fullid,x,y,unitType=72,-1896272000,0,1441796,40,26,7
moves,xp,xpNeeded,busy=4,0,25,false
uiAllowed,currentAllowed=true,true
uiChoices,currentChoices={14,15,16},{14,15,16}
has,checks,writes={},{},0
function noWrite()writes=writes+1;error('read must not mutate')end
exp={GetExperiencePoints=function()return xp end,GetExperienceForNextLevel=function()return xpNeeded end,
 GetPromotions=function()local t={};for i,v in pairs(has)do if v then t[#t+1]=i end end;return t end,
 HasPromotion=function(_,i)return has[i]==true end,SetPromotion=noWrite}
unit={GetOwner=function()return owner end,GetID=function()return fullid end,
 GetX=function()return x end,GetY=function()return y end,GetUnitType=function()return unitType end,
 GetMovesRemaining=function()return moves end,GetExperience=function()return exp end}
UnitManager={GetUnit=function(p,i)assert(p==0 and i==4);return unit end,
 CanStartCommand=function(u,command,loose,results)
  assert(u==unit and command==101 and results==true);checks[#checks+1]=loose
  if loose then return uiAllowed,{[102]=uiChoices}end
  return currentAllowed,{[102]=currentChoices}
 end,RequestCommand=noWrite,RequestOperation=noWrite}
UnitCommandTypes={PROMOTE=101};UnitCommandResults={PROMOTIONS=102}
Game={GetLocalPlayer=function()return 0 end,GetCurrentGameTurn=function()return turn end}
GameConfiguration={GetValue=function()return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return 'CIVILIZATION_SUMERIA'end}}
GameInfo={Units={[7]={UnitType='UNIT_APOSTLE',NumRandomChoices=3}},UnitPromotions={}}
for i=14,22 do
 GameInfo.UnitPromotions[i]={Index=i,UnitPromotionType='PROMOTION_TEST_'..i,
 Name='候选 '..i,Description='描述 '..i}
end
Locale={Lookup=function(value)return value end}
UI={IsGameCoreBusy=function()return busy end,SetInterfaceMode=noWrite,RequestPlayerOperation=noWrite}
''' + patch)

    async def execute_in_named_state(self, context, source):
        assert context == "InGame"
        self.queries.append((context, source))
        self.rows.clear()
        self.lua.execute(source)
        return list(self.rows)

    async def execute_read(self, source):
        pytest.fail("Promotion UI/current command facts must use InGame")

    async def execute_write(self, source):
        pytest.fail("Promotion observation must use the named read context")

    def facts(self):
        values = [self.lua.eval(k) for k in ("turn", "seed", "owner", "fullid", "x", "y", "moves", "xp", "writes")]
        return ["NaN" if type(v) is float and math.isnan(v) else v for v in values]


def observe(conn, unit_id=1441796):
    state = GameState(conn)
    before = conn.facts()
    result = asyncio.run(state.get_unit_promotions(unit_id))
    assert conn.facts() == before
    assert len(conn.queries) == 1
    return result, state


def test_promotion_identity_uses_the_standard_unit_type_accessor():
    result, _ = observe(PromotionReadConn("""
unit.GetType=unit.GetUnitType;unit.GetUnitType=nil
GameInfo.Units[7].UnitType='UNIT_LAHORE_NIHANG'
"""))
    assert result.unit_type == "UNIT_LAHORE_NIHANG"
    assert result.current_candidates == [14, 15, 16]


def test_owned_promotion_is_shown_without_claiming_it_is_selectable():
    result, _ = observe(PromotionReadConn("has[14]=true"))
    assert result.promotions[0].has_promotion is True
    assert result.promotions[0].can_select_now is False
    assert "owned:yes, selectable now:no" in narrate.narrate_unit_promotions(result)


@pytest.mark.parametrize("patch,field", [
    ("currentAllowed=nil", "current.allowed"),
    ("currentAllowed=1", "current.allowed"),
    ("currentChoices=nil", "current.candidates"),
    ("currentChoices={14,14}", "current.candidates"),
    ("currentChoices={14,'15'}", "current.candidates"),
    ("currentChoices={14,999}", "current.candidates"),
    ("UnitManager.CanStartCommand=function()error('unavailable')end", "current.candidates"),
])
def test_unreadable_native_permission_or_set_never_becomes_false_or_empty(patch, field):
    result, _ = observe(PromotionReadConn(patch))
    assert result.status == "partial" and field in result.unknown_fields
    if field == "current.allowed":
        assert result.can_promote_now is None
    else:
        assert result.current_candidates is None
    if result.promotions:
        assert all(p.can_select_now is None for p in result.promotions)


def test_missing_both_sets_is_unknown_not_no_available_promotions():
    result, _ = observe(PromotionReadConn("uiChoices=nil;currentChoices=nil"))
    assert result.promotions is None
    assert result.ui_candidates is result.current_candidates is None
    assert "candidate indices: unknown" in narrate.narrate_unit_promotions(result)


def test_native_known_empty_sets_are_explicitly_distinct():
    result, _ = observe(PromotionReadConn("uiAllowed=false;currentAllowed=false;uiChoices={};currentChoices={}"))
    assert result.status == "ready" and result.promotions == []
    assert result.ui_candidates == result.current_candidates == []
    assert "none (known empty)" in narrate.narrate_unit_promotions(result)


@pytest.mark.parametrize("patch", [
    "fullid=1507332",
    "owner=1",
    "local calls=0;Game.GetCurrentGameTurn=function()calls=calls+1;return calls==1 and turn or turn+1 end",
    "local calls=0;GameConfiguration.GetValue=function()calls=calls+1;return calls==1 and seed or seed+1 end",
    "local calls=0;unit.GetX=function()calls=calls+1;return calls==1 and 40 or 41 end",
])
def test_replaced_unit_or_changing_world_discards_mixed_facts(patch):
    result, _ = observe(PromotionReadConn(patch))
    assert result.status == "unknown" and result.promotions is None
    assert result.can_promote_now is None


@pytest.mark.parametrize("patch,field", [
    ("moves=math.huge", "moves"),
    ("xp=0/0", "xp"),
    ("exp.GetExperienceForNextLevel=nil", "xp_needed"),
    ("exp.HasPromotion=function()return nil end", "promotion.14.has_promotion"),
    ("UI.IsGameCoreBusy=nil", "core_busy"),
])
def test_optional_reference_unknown_does_not_filter_native_free_candidates(patch, field):
    result, _ = observe(PromotionReadConn(patch))
    assert result.status == "partial" and field in result.unknown_fields
    assert result.ui_candidates == result.current_candidates == [14, 15, 16]
    if field.startswith("promotion.") or field == "core_busy":
        assert all(p.can_select_now is None for p in result.promotions)
    else:
        assert all(p.can_select_now is True for p in result.promotions)


@pytest.mark.parametrize("value", [True, -1, 1.5, "1441796"])
def test_invalid_id_is_rejected_without_native_query(value):
    conn = PromotionReadConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).get_unit_promotions(value))
    assert conn.queries == [] and conn.lua.eval("writes") == 0


@pytest.mark.parametrize("tamper", [
    lambda rows: [],
    lambda rows: rows + rows[:1],
    lambda rows: [rows[0].replace('"requested_unit_id":1441796', '"requested_unit_id":1507332')],
    lambda rows: [rows[0].replace('"current_candidates":[14,15,16]', '"current_candidates":[14,14,16]')],
    lambda rows: [rows[0].replace('"can_promote_now":true', '"can_promote_now":1')],
    lambda rows: [rows[0].replace('"moves":4', '"moves":4,"moves":0')],
])
def test_invalid_or_duplicate_native_receipts_stay_unknown(tamper):
    conn = PromotionReadConn()
    conn.lua.execute(unit_promotions.build(1441796))
    rows = [r for r in conn.rows if r.startswith("UNIT_PROMOTIONS|")]
    result = unit_promotions.parse(tamper(rows), 1441796)
    assert result.status == "unknown" and result.promotions is None


STDIO_DRIVER = '''
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from test_unit_promotion_candidates import PromotionReadConn
from civ_mcp import server
conn=PromotionReadConn();conn.is_connected=True
before=conn.facts()
def persist():
 Path(sys.argv[1]).write_text(json.dumps({'before':before,'after':conn.facts(),
  'queries':len(conn.queries),'command_checks':[conn.lua.eval('checks[1]'),conn.lua.eval('checks[2]')],
  'pending':game.pending_action_summary,'end_turn_pending':game._pending_end_turn}))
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


def test_named_promotions_real_stdio_uses_one_native_read_and_no_submission(tmp_path):
    from io import StringIO
    from pathlib import Path
    import sys
    from mcp import StdioServerParameters
    from civ_api import serve
    from civ_api import Evidence
    project = Path(__file__).resolve().parents[1]
    driver = tmp_path / "driver.py"
    driver.write_text(STDIO_DRIVER)
    receipt = tmp_path / "receipt.json"
    evidence = Evidence(project, ["unit-promotion-stdio"], str(tmp_path / "evidence"))
    state, events = {}, []
    command = "unit promotions 1441796"
    status = asyncio.run(serve(evidence, state, offline=False, timeout=5,
        source=StringIO("unit promote 1441796 PROMOTION_TEST_14 --dry-run\n" + command + "\npending\nquit\n"), emit=events.append,
        server=StdioServerParameters(command=sys.executable,
            args=[str(driver), str(receipt), str(project / "tests")], cwd=str(project))))
    engine = json.loads(receipt.read_text())
    assert status == "PASS" and state["tool_calls"] == 1
    assert engine["queries"] == 1 and engine["command_checks"] == [True, False]
    assert engine["before"] == engine["after"] and engine["pending"] is None
    assert engine["end_turn_pending"] is False
    dry = next(row for row in events if row["event"] == "dry_run")
    assert dry["scope"] == "schema_only" and dry["would_send"] is False
    assert dry["potentially_mutating"] is True
    result = next(row for row in events if row["event"] == "tool_result" and row["tool"] == "get_unit_promotions")
    text = next(row["text"] for row in result["result"]["content"] if row["type"] == "text")
    assert "Current candidate indices: 14,15,16" in text
    assert "PROMOTION_TEST_22" not in text


def test_owned_promotions_are_still_identifiable_after_choices_disappear():
    result, _ = observe(PromotionReadConn(
        "has[16]=true;uiAllowed=false;currentAllowed=false;uiChoices=nil;currentChoices=nil"))
    assert result.promotions is None
    assert result.promotion_count == 1
    assert "PROMOTION_TEST_16" in narrate.narrate_unit_promotions(result)


@pytest.mark.parametrize("change", [
    "exp.GetPromotions=function()return {14}end",
    "has[14]=true;exp.GetPromotions=function()return {}end",
])
def test_contradictory_native_ownership_cannot_authorize_a_promotion(change):
    result, _ = observe(PromotionReadConn(change))
    assert result.status == "unknown" and result.promotions is None


@pytest.mark.parametrize("patch,status", [
    ("fullid=1507332", "unknown"),
    ("currentChoices=nil", "partial"),
])
def test_incomplete_promotion_query_keeps_its_status_through_mcp(patch, status):
    from test_server import make_ctx
    conn = PromotionReadConn(patch)
    report = asyncio.run(server.get_unit_promotions(make_ctx(game=GameState(conn)), 1441796))
    assert report.outcome["status"] == status
    assert report.outcome["data"]["unknown_fields"]
    if status == "unknown":
        assert report.outcome["data"]["next_command"] == "unit list"
    assert conn.lua.eval("writes") == 0


@pytest.mark.parametrize("change", [
    lambda d: d.update(unknown_fields=["current.allowed"], status="partial"),
    lambda d: d.update(can_promote_now=None),
    lambda d: d.update(unknown_fields=["unrelated"], status="partial"),
    lambda d: d.update(core_busy=None, unknown_fields=["moves"], status="partial"),
    lambda d: d["promotions"][0].update(has_promotion=None),
])
def test_candidate_completeness_must_describe_the_missing_facts(change):
    conn = PromotionReadConn()
    conn.lua.execute(unit_promotions.build(1441796))
    report, = [json.loads(row.partition("|")[2]) for row in conn.rows if row.startswith("UNIT_PROMOTIONS|")]
    change(report)
    result = unit_promotions.parse(["UNIT_PROMOTIONS|" + json.dumps(report)], 1441796)
    assert result.status == "unknown" and result.promotions is None
