import asyncio
import json

import pytest

from civ_api import GameState, compact_result, parse_command, server
from test_server import make_ctx
from test_unit_transforms import PromotionConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
UNIT = 196608
NAME = '北境 "第一" | 炮队 \\ 甲'


def military(patch=""):
    conn = PromotionConn()
    conn.lua.execute("""
info=GameInfo.Units[1]
info.UnitType,info.Name='UNIT_FIELD_CANNON','LOC_UNIT_FIELD_CANNON_NAME'
info.Domain,info.FormationClass='DOMAIN_LAND','FORMATION_CLASS_LAND_COMBAT'
rawName,level,capability=info.Name,3,true
u.GetName=function() return rawName end
exp.GetLevel=function() return level end
Locale.Lookup=function(s) return s==info.Name and '野战加农炮' or s end
GameCapabilities={HasCapability=function(k) assert(k=='CAPABILITY_RENAME');return capability end}
UnitCommandTypes.NAME_UNIT=-31
UnitCommandTypes.PARAM_NAME=-32
UnitManager.CanStartCommand=function(actor,cmd,visible,details)
 assert(actor==u and cmd==-31)
 if visible==true then return true end
 assert(visible==false and details==true)
 if afterCheck then afterCheck() end
 return actor.allowed
end
UnitManager.RequestCommand=function(actor,cmd,params)
 assert(actor==u and cmd==-31 and nativeContext=='ingame' and type(params[-32])=='string')
 table.insert(submissions,{id=actor.id,name=params[-32]})
 if not deferred then rawName=params[-32] end
 if lockName then actor.allowed=false end
 if fail_request then error('request interrupted') end
 return reply
end
""" + patch)
    return conn


def test_cli_observes_default_name_names_once_and_respects_subsequent_native_refusal():
    conn = military("""
lockName=true
u.GetBuildCharges=function() return 0 end
u.GetGreatPerson=function() return nil end
u.GetMaxMoves=function() return 3 end
u.GetMaxDamage=function() return 100 end
u.GetCombat=function() return 50 end
u.GetRangedCombat=function() return 60 end
u.GetAttacksRemaining=function()return 0 end
""")
    game = GameState(conn)
    ctx = make_ctx(game=game)

    def command(text):
        intent = parse_command(text)
        tool = server.mcp._tool_manager.get_tool(intent.tool)
        result = asyncio.run(tool.run(intent.arguments, context=ctx))
        if isinstance(result, str):
            return json.loads(result)
        outcome = compact_result(result.model_dump(mode="json"))["structuredContent"]["outcome"]
        return outcome["data"] if outcome["kind"] == "query" else outcome

    before = command("unit naming 196608")
    assert before["status"] == "ok" and conn.lua.eval("#submissions") == 0
    facts = before["data"]
    assert facts["unit_id"] == UNIT and facts["unit_type"] == "UNIT_FIELD_CANNON" and facts["level"] == 3
    assert facts["current_name"] == "LOC_UNIT_FIELD_CANNON_NAME" and facts["display_name"] == "野战加农炮"
    assert facts["custom_name"] is False and facts["can_name"] is True
    first = command(f"unit name 196608 '{NAME}'")
    assert first["status"] == "confirmed" and first["data"]["submitted"] is True
    assert first["data"]["before_name"] == facts["current_name"] and first["data"]["name_action"] == "name"
    assert first["data"]["current_name"] == conn.lua.eval("submissions[1].name") == NAME
    after = command("unit naming 196608")["data"]
    assert after["custom_name"] is True and after["display_name"] == after["current_name"] == NAME
    assert after["command_visible"] is True and after["command_allowed"] is False
    assert after["can_name"] is False and after["reason"] == "RENAME_NOT_ALLOWED"
    refused = command("unit name 196608 第二炮队")
    assert refused["status"] == "not_submitted" and refused["data"]["reason"] == "RENAME_NOT_ALLOWED"
    noop = command(f"unit name 196608 '{NAME}'")["data"]
    assert noop["noop"] is True and noop["submitted"] is False and noop["name_action"] == "unchanged"
    unit, = asyncio.run(game.get_units())
    assert (unit.unit_id, unit.unit_type, unit.name) == (UNIT, "UNIT_FIELD_CANNON", NAME)
    assert conn.lua.eval("#submissions") == 1 and conn.lua.eval("rawName") == NAME


@pytest.mark.parametrize("kind,domain,formation", [
    ("UNIT_SCOUT", "LAND", "LAND_COMBAT"), ("UNIT_WARRIOR_MONK", "LAND", "LAND_COMBAT"),
    ("UNIT_GIANT_DEATH_ROBOT", "LAND", "LAND_COMBAT"), ("UNIT_HERO_HERCULES", "LAND", "LAND_COMBAT"),
    ("UNIT_AIRCRAFT_CARRIER", "SEA", "NAVAL"), ("UNIT_BOMBER", "AIR", "AIR"),
    ("UNIT_MILITARY_ENGINEER", "LAND", "SUPPORT"),
])
def test_permitted_rename_uses_native_permission_across_unit_classes(kind, domain, formation):
    conn = military("rawName='旧名';level=1;u.GetMilitaryFormation=function()return 2 end")
    info = conn.lua.globals().info
    info.UnitType, info.Domain, info.FormationClass = kind, "DOMAIN_" + domain, "FORMATION_CLASS_" + formation
    game = GameState(conn)
    facts = asyncio.run(game.get_unit_naming(UNIT))["data"]
    assert facts["custom_name"] is True and facts["can_name"] is True and facts["level"] == 1
    result = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert result["status"] == "confirmed" and result["data"]["name_action"] == "rename"
    assert result["data"]["before_name"] == "旧名" and result["data"]["unit_type"] == kind
    assert result["data"]["current_name"] == conn.lua.eval("rawName") == NAME
    assert conn.lua.eval("#submissions==1 and submissions[1].id==196608")


@pytest.mark.parametrize("patch,allowed,reason", [
    ("info.UnitType='UNIT_BUILDER';info.FormationClass='FORMATION_CLASS_CIVILIAN'", False, "NOT_MILITARY_UNIT"),
    ("info.UnitType='UNIT_ROCK_BAND'", False, "NOT_MILITARY_UNIT"),
    ("info.FormationClass=nil", None, "UNIT_CLASS_UNKNOWN"),
    ("capability=false", False, "RENAME_DISABLED"),
    ("capability=nil", None, "RENAME_CAPABILITY_UNKNOWN"),
    ("level=9;u.allowed=false", False, "CANNOT_NAME_UNIT"),
    ("u.allowed=nil", None, "UNIT_NAME_PERMISSION_UNKNOWN"),
    ("UnitManager.CanStartCommand=nil", None, "UNIT_NAME_PERMISSION_UNKNOWN"),
    ("UnitCommandTypes.PARAM_NAME=nil", None, "NAME_COMMAND_UNAVAILABLE"),
    ("u.GetName=nil", None, "UNIT_NAME_UNKNOWN"),
    ("info.Name=nil", None, "UNIT_NAME_UNKNOWN"),
    ("GameConfiguration.IsPaused=function()return true end", False, "TURN_INACTIVE"),
])
def test_disallowed_and_unknown_permissions_do_not_submit(patch, allowed, reason):
    conn = military(patch)
    game = GameState(conn)
    report = asyncio.run(game.get_unit_naming(UNIT))
    assert report["data"]["can_name"] is allowed and report["data"]["reason"] == reason
    if allowed is None:
        assert report["status"] == "partial" and "can_name" in report["unknown_fields"]
    result = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert result["status"] == "not_submitted" and result["data"]["reason"] == reason
    assert conn.lua.eval("#submissions") == 0


def test_missing_level_and_localization_never_determine_permission():
    conn = military("u.GetExperience=nil;Locale=nil")
    game = GameState(conn)
    report = asyncio.run(game.get_unit_naming(UNIT))
    assert set(report["unknown_fields"]) == {"level", "display_name"} and report["data"]["can_name"] is True
    result = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert result["status"] == "confirmed" and result["data"]["current_name"] == NAME
    assert result["data"]["display_name"] is None and conn.lua.eval("#submissions") == 1


def test_native_type_key_cannot_clear_an_existing_name():
    conn = military("rawName='旧名'")
    result = asyncio.run(GameState(conn).name_unit(UNIT, "LOC_UNIT_FIELD_CANNON_NAME"))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("rawName=='旧名' and #submissions==0")


def test_custom_text_equal_to_the_translated_type_is_not_the_default_key():
    conn = military()
    game = GameState(conn)
    result = asyncio.run(game.name_unit(UNIT, "野战加农炮")).outcome
    assert result["status"] == "confirmed" and result["data"]["submitted"] is True
    report = asyncio.run(game.get_unit_naming(UNIT))["data"]
    assert report["current_name"] == report["display_name"] == "野战加农炮"
    assert report["custom_name"] is True and report["default_name"] == "LOC_UNIT_FIELD_CANNON_NAME"
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("setup,error", [
    ("units[196608]=nil", "UNIT_NOT_FOUND"),
    ("u.id=262144", "UNIT_ID_CHANGED"),
    (r"u.GetType=function() error('UNIT_NOT_FOUND\nstack traceback:\n\t[C]: in function assert',0) end", "UNIT_NOT_FOUND"),
    (r"u.GetType=function() error('cannot inspect actor\nstack traceback:\n\t[C]: in function assert',0) end",
     "UNIT_NAMING_UNAVAILABLE|cannot inspect actor"),
])
def test_native_errors_keep_reason_without_lua_traceback(setup, error):
    conn = military(setup)
    game = GameState(conn)
    report = asyncio.run(game.get_unit_naming(UNIT))
    assert report == {"status": "unknown", "data": None, "error": error}
    refusal = asyncio.run(game.name_unit(UNIT, NAME))
    assert refusal == "Error: UNIT_NAME_REFUSED|" + error
    assert refusal.outcome["data"]["reason"] == error.partition("|")[0] and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "u.id=262144", "u.type=2", "u.GetOwner=function()return 1 end", "u.GetX=function()return -1 end",
    "turn=turn+1", "seed=seed+1", "busy=true", "rawName='changed'", "info.UnitType='UNIT_ROCK_BAND'",
    "u.GetName=function()u.id=262144;return rawName end",
])
def test_changed_actor_or_world_during_permission_check_never_submits(change):
    conn = military("function afterCheck() " + change + " end")
    result = asyncio.run(GameState(conn).name_unit(UNIT, NAME))
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "units[196608]=nil",
    "units[196608]=setmetatable({id=262144},{__index=u})",
    "units[196608]=setmetatable({GetName=function()return '别名' end},{__index=u})",
])
@pytest.mark.parametrize("read,query,status,sent", [
    (2, True, "unknown", 0),
    (2, False, "not_submitted", 0),
    (3, False, "unknown", 1),
])
def test_name_read_cannot_authorize_or_confirm_a_vanished_or_replaced_unit(change, read, query, status, sent):
    conn = military(f"""
reads=0
u.GetName=function()
 reads=reads+1
 if reads=={read} then {change} end
 return rawName
end
""")
    game = GameState(conn)
    if query:
        report = asyncio.run(game.get_unit_naming(UNIT))
        assert report["status"] == status and report["data"] is None
    else:
        assert asyncio.run(game.name_unit(UNIT, NAME)).outcome["status"] == status
    assert conn.lua.eval("#submissions") == sent


def test_submit_uses_the_current_native_handle_after_reading_the_name():
    conn = military("""
function afterCheck()
 u.GetName=function()
  u=setmetatable({GetName=function()return rawName end},{__index=u})
  units[196608]=u
  return rawName
 end
end
""")
    result = asyncio.run(GameState(conn).name_unit(UNIT, NAME))
    assert result.outcome["status"] == "confirmed" and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("identifier,name", [
    (0, NAME), (262144, NAME), (-1, NAME), (2**32, NAME), (True, NAME),
    (UNIT, ""), (UNIT, " "), (UNIT, "a\nb"), (UNIT, "a\0b"), (UNIT, "名" * 49),
])
def test_requires_full_id_and_valid_name(identifier, name):
    conn = military()
    game = GameState(conn)
    if identifier != UNIT:
        assert asyncio.run(game.get_unit_naming(identifier))["data"] is None
    result = asyncio.run(game.name_unit(identifier, name))
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "u.id=262144", "u.type=2", "u.GetOwner=function()return 1 end", "units[196608]=nil",
    "turn=turn+1", "seed=seed+1", "busy=true", "rawName='other'", "info.UnitType='UNIT_ROCK_BAND'",
    "u.GetName=function()u.id=262144;return rawName end",
])
def test_interrupted_readback_never_confirms_or_resends(change):
    conn = military("deferred=true")
    game = GameState(conn)
    assert asyncio.run(game.name_unit(UNIT, NAME)).outcome["status"] == "unknown"
    conn.lua.execute("rawName=submissions[1].name;" + change)
    assert asyncio.run(game.name_unit(UNIT, NAME)).outcome["status"] == "unknown"
    assert game.pending_action_summary and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("patch", ["reply=false", "fail_request=true"])
def test_uncertain_native_return_is_not_a_confirmed_name_even_if_text_matches(patch):
    conn = military(patch)
    game = GameState(conn)
    result = asyncio.run(game.name_unit(UNIT, NAME))
    assert result.outcome["status"] == "unknown" and result.outcome["data"]["acknowledged"] is False
    assert conn.lua.eval("rawName") == NAME and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("field,other", [("current_name", "不同"), ("unit_id", 262144), ("token", "wrong")])
def test_mismatched_receipt_cannot_acknowledge_another_intent(field, other):
    conn = military()
    send = conn.execute_write

    async def mismatched(code):
        rows = await send(code)
        for i, row in enumerate(rows):
            if row.startswith("UNIT_NAME_CONFIRMED|"):
                data = json.loads(row.split("|", 1)[1])
                data[field] = other
                rows[i] = "UNIT_NAME_CONFIRMED|" + json.dumps(data)
        return rows

    conn.execute_write = mismatched
    game = GameState(conn)
    assert asyncio.run(game.name_unit(UNIT, NAME)).outcome["status"] == "unknown"
    conn.execute_write = send
    assert asyncio.run(game.name_unit(UNIT, NAME)).outcome["status"] == "confirmed"
    assert conn.lua.eval("#submissions") == 1


def test_lost_ack_and_delayed_readback_only_confirm_original_intent():
    conn = military("deferred=true")
    conn.lose_reply = True
    game = GameState(conn)
    first = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert first["status"] == "unknown"
    conn.lua.execute("rawName=submissions[1].name")
    other = asyncio.run(game.name_unit(UNIT, "不同名字")).outcome
    assert other["code"] == "OUTCOME_UNKNOWN" and other["data"]["submitted"] is False
    settled = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert settled["status"] == "confirmed" and settled["data"]["request_id"] == first["data"]["request_id"]
    assert settled["data"]["current_name"] == NAME and conn.lua.eval("#submissions") == 1


def test_same_name_lost_readback_keeps_submission_false_on_retry():
    conn = military()
    conn.lua.globals().rawName = NAME
    game = GameState(conn)
    send = conn.execute_write

    async def fail_read(code):
        if 'UNIT_NAME_CONFIRMED|' in code:
            raise OSError('read interrupted')
        return await send(code)

    conn.execute_write = fail_read
    first = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert first["status"] == "unknown" and conn.lua.eval("#submissions") == 0
    assert first["data"]["submitted"] is False and first["data"]["original_submitted"] is False
    conn.execute_write = send
    settled = asyncio.run(game.name_unit(UNIT, NAME)).outcome
    assert settled["status"] == "confirmed" and settled["data"]["noop"] is True
    assert settled["data"]["submitted"] is False and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("patch,status", [("u.GetExperience=nil", "partial"), ("units[196608]=nil", "unknown")])
def test_query_preserves_incomplete_evidence_in_compact_results(patch, status):
    ctx = make_ctx(game=GameState(military(patch)))
    intent = parse_command("unit naming 196608")
    tool = server.mcp._tool_manager.get_tool(intent.tool)
    result = asyncio.run(tool.run(intent.arguments, context=ctx))
    outcome = compact_result(result.model_dump(mode="json"))["structuredContent"]["outcome"]
    assert outcome["kind"] == "query" and outcome["status"] == outcome["data"]["status"] == status
    if status == "partial":
        assert "level" in outcome["data"]["unknown_fields"]
    else:
        assert outcome["data"]["error"] == "UNIT_NOT_FOUND"
