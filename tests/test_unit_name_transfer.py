import asyncio

import pytest

from civ_api import GameState, compact_result, server
from test_unit_formations import FormationConn, ctx_for
from test_unit_transforms import TransformConn
from test_upgrade_replacement import ReplacementConn


@pytest.mark.parametrize("action,domain,keep_target", [
    ("corps", "LAND", True), ("army", "LAND", False),
    ("corps", "SEA", False), ("army", "SEA", True),
])
def test_merge_reports_both_original_names_and_actual_survivor_on_cli_wire(action, domain, keep_target):
    conn = FormationConn()
    actor_name = '长风|---END---\nERR:UNIT_FORMATION_OBSERVED|"甲"'
    conn.lua.globals().first = actor_name
    conn.lua.globals().keepTarget = keep_target
    conn.lua.globals().domain = "DOMAIN_" + domain
    conn.lua.execute("""
GameInfo.Units={[1]={Name="LOC_DEFAULT",Domain=domain,UnitType=domain=="DOMAIN_SEA" and "UNIT_CARAVEL" or "UNIT_INFANTRY"}}
Locale={Lookup=function(s)return "名称："..s end}
units[196608].GetName=function()return first end
units[196609].GetName=function()return "长城" end
""")
    if action == "army":
        conn.lua.execute("units[196608].military=1")
    tool = server.mcp._tool_manager.get_tool("set_unit_formation")
    args = {"unit_id": 196608, "action": action, "target_unit_id": 196609}
    result = asyncio.run(tool.run(args, context=ctx_for(GameState(conn))))
    displayed = compact_result(result.model_dump(mode="json"))
    survivor = 196609 if keep_target else 196608
    assert displayed["content"][0]["text"] == f"FORMATION_CONFIRMED|{action}|unit:{survivor}"
    outcome = displayed["structuredContent"]["outcome"]
    assert outcome["status"] == "confirmed"
    transfer = outcome["data"]["name_transfer"]
    actor, target = transfer["before"]
    assert (actor["unit_id"], actor["current_name"], actor["name_retained"]) == (196608, actor_name, not keep_target)
    assert (target["unit_id"], target["current_name"], target["name_retained"]) == (196609, "长城", keep_target)
    name = "长城" if keep_target else actor_name
    assert transfer["after"] == {"unit_id": survivor, "current_name": name, "display_name": "名称：" + name, "custom_name": True}
    assert conn.lua.eval("#submissions") == 1


def test_merge_can_keep_consumed_units_name_without_rebinding_the_survivor():
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={Name="LOC_DEFAULT"}}
units[196608].GetName=function()return "LOC_DEFAULT" end
units[196609].GetName=function()return "红旗" end
local apply=applyFormation
function applyFormation(u,command,params)
 local other=units[params.target]
 apply(u,command,params)
 u.GetName=other.GetName
end
""")
    conn.lose_reply = True
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.change_unit_formation(0, "corps", 1))
    result = asyncio.run(game.change_unit_formation(0, "corps", 1))
    transfer = result.outcome["data"]["name_transfer"]
    actor, target = transfer["before"]
    assert actor["custom_name"] is False and actor["name_retained"] is None
    assert target["unit_id"] == 196609 and target["name_retained"] is True
    assert transfer["after"]["unit_id"] == 196608 and transfer["after"]["current_name"] == "红旗"
    assert conn.lua.eval("#submissions") == 1


def test_link_and_unlink_do_not_report_a_name_transfer():
    game = GameState(FormationConn())
    for action, target in (("link", 196609), ("unlink", None)):
        result = asyncio.run(game.change_unit_formation(196608, action, target))
        assert result.outcome["status"] == "confirmed" and "name_transfer" not in result.outcome["data"]


@pytest.mark.parametrize("info,custom", [
    ("{Index=1,Name='LOC_WARRIOR'}", False), ("{Index=2,Name='LOC_OTHER'}", None), ("{}", None),
])
def test_default_or_unverifiable_type_names_are_not_reported_as_lost(info, custom):
    conn = TransformConn()
    conn.lua.execute("GameInfo.Units[1]=" + info + """
GameInfo.Units[1].UnitType='UNIT_WARRIOR'
GameInfo.Units[2].Name='LOC_SWORDSMAN'
u.GetName=function(self)return self.type==1 and 'LOC_WARRIOR' or 'LOC_SWORDSMAN' end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(196608))
    transfer = result.outcome["data"]["name_transfer"]
    source, = transfer["before"]
    assert source["custom_name"] is custom and source["name_retained"] is None
    assert transfer["after"]["custom_name"] is False


@pytest.mark.parametrize("default,observed,custom,retained", [
    ("LOC_UNIT_SWORDSMAN_NAME", "LOC_UNIT_SWORDSMAN_NAME", False, False),
    (None, "LOC_UNIT_SWORDSMAN_NAME", None, None),
    (None, "新名", None, None),
    ("LOC_UNIT_OTHER_NAME", "新名", True, False),
    ("LOC_UNIT_OTHER_NAME", "LOC_UNIT_SWORDSMAN_NAME", True, True),
])
def test_upgrade_checks_the_new_type_default_before_reporting_retention(default, observed, custom, retained):
    conn = TransformConn()
    conn.lua.globals().targetDefault = default
    conn.lua.globals().observed = observed
    conn.lua.execute("""
GameInfo.Units[1].Name='LOC_UNIT_WARRIOR_NAME'
GameInfo.Units[2].Name=targetDefault
u.GetName=function(self)return self.type==1 and 'LOC_UNIT_SWORDSMAN_NAME' or observed end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(196608))
    transfer = result.outcome["data"]["name_transfer"]
    source, = transfer["before"]
    assert source["custom_name"] is True
    assert transfer["after"]["current_name"] == observed and transfer["after"]["custom_name"] is custom
    assert source["name_retained"] is retained


def test_merge_with_unknown_final_default_reports_neither_inheritance_nor_loss():
    conn = FormationConn()
    conn.lua.execute("""
GameInfo.Units={[1]={Name='LOC_DEFAULT'}}
units[196608].GetName=function()return '甲' end
units[196609].GetName=function()return '乙' end
local apply=applyFormation
function applyFormation(u,command,params)
 apply(u,command,params)
 GameInfo.Units[1].Name=nil
end
""")
    result = asyncio.run(GameState(conn).change_unit_formation(196608, "corps", 196609))
    transfer = result.outcome["data"]["name_transfer"]
    assert transfer["after"]["current_name"] == "甲" and transfer["after"]["custom_name"] is None
    assert [source["name_retained"] for source in transfer["before"]] == [None, None]


@pytest.mark.parametrize("stale,current", [("别名", "原名"), ("原名", "别名")])
def test_same_id_conflicting_name_readback_cannot_prove_loss_or_retention(stale, current):
    conn = TransformConn()
    conn.lua.globals().stale = stale
    conn.lua.globals().current = current
    conn.lua.execute("""
GameInfo.Units[1].Name='LOC_WARRIOR'
GameInfo.Units[2].Name='LOC_SWORDSMAN'
u.GetName=function(self)
 if self.type==1 then return '原名' end
 units[196608]=setmetatable({GetName=function()return current end},{__index=u})
 return stale
end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(196608))
    assert result.outcome["status"] == "confirmed" and conn.lua.eval("#submissions") == 1
    transfer = result.outcome["data"]["name_transfer"]
    assert transfer["after"]["current_name"] is None and transfer["before"][0]["name_retained"] is None


@pytest.mark.parametrize("name,retained", [("前锋", True), ("LOC_CROSSBOWMAN", False), (None, None)])
def test_replacement_upgrade_uses_raw_names_and_exact_id_chain(name, retained):
    conn = ReplacementConn()
    conn.lua.globals().after = name
    conn.lua.execute("""
GameInfo.Units[28].Name="LOC_ARCHER"
GameInfo.Units[47].Name="LOC_CROSSBOWMAN"
Locale={Lookup=function()return "同名" end}
u.GetName=function()return "前锋" end
local apply=applyReplacement
function applyReplacement()
 apply()
 replacement.GetName=function()return after end
end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.startswith("UPGRADED|unit:1245193|type:28->47,old_unit:655363,replacement:confirmed")
    transfer = result.outcome["data"]["name_transfer"]
    source, = transfer["before"]
    assert (source["unit_id"], source["current_name"]) == (655363, "前锋")
    assert source["name_retained"] is retained
    assert (transfer["after"]["unit_id"], transfer["after"]["current_name"]) == (1245193, name)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("getter", ["return '神机'", "return nil", "return false", "return ''", "error('unknown')",
                                   "return string.rep('甲',500)"])
def test_in_place_upgrade_tolerates_unreadable_or_oversize_names(getter):
    conn = TransformConn()
    conn.lua.execute("""
GameInfo.Units[1].Name='LOC_WARRIOR'
GameInfo.Units[2].Name='LOC_SWORDSMAN'
u.GetName=function(self)
 if self.type==1 then return '神机' end
 """ + getter + """
end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(196608))
    assert result == "UPGRADED|unit:196608|type:1->2"
    transfer = result.outcome["data"]["name_transfer"]
    source, = transfer["before"]
    assert source["unit_id"] == transfer["after"]["unit_id"] == 196608
    assert source["name_retained"] is (True if getter == "return '神机'" else None)
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.usefixtures("fast_action_confirmation")
def test_identical_names_cannot_confirm_an_unproven_replacement():
    conn = ReplacementConn()
    conn.lua.execute("""
u.GetName=function()return "戍边" end
Events.UnitUpgraded.Fire=function()end
local apply=applyReplacement
function applyReplacement() apply();replacement.GetName=u.GetName end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.outcome["status"] == "unknown" and "name_transfer" not in result.outcome["data"]
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.usefixtures("fast_action_confirmation")
@pytest.mark.parametrize("change", ["units[655363]=u", "replacement.id=1310729", "turn=turn+1"])
def test_upgrade_rechecks_both_identities_after_native_name_reads(change):
    conn = ReplacementConn()
    conn.lua.execute("""
local apply=applyReplacement
function applyReplacement()
 apply()
 replacement.GetName=function() """ + change + """;return "同名" end
end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.outcome["status"] == "unknown" and "name_transfer" not in result.outcome["data"]
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("damage", ["token", "old_id", "new_id", "encoding", "missing", "duplicate"])
def test_unbound_name_evidence_cannot_change_the_upgrade_receipt(damage):
    class Damaged(ReplacementConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            for i, row in enumerate(rows):
                if row.startswith("UNIT_NAME_TRANSFER|"):
                    tag, token, old, new = row.split("|")
                    rows[i:i+1] = {
                        "token": [f"{tag}|stale|{old}|{new}"],
                        "old_id": [row.replace("|655363,", "|720899,")],
                        "new_id": [row.replace("|1245193,", "|1310729,")],
                        "encoding": [f"{tag}|{token}|{old}|1245193,ff,?,true"],
                        "missing": [],
                        "duplicate": [row, row],
                    }[damage]
                    break
            return rows

    conn = Damaged()
    conn.lua.execute("""
GameInfo.Units[28].Name='LOC_ARCHER'
GameInfo.Units[47].Name='LOC_CROSSBOWMAN'
local apply=applyReplacement
function applyReplacement() apply();replacement.GetName=u.GetName end
""")
    result = asyncio.run(GameState(conn).upgrade_unit(655363))
    assert result.outcome["status"] == "confirmed"
    transfer = result.outcome["data"]["name_transfer"]
    assert transfer["before"][0]["name_retained"] is None and transfer["after"]["current_name"] is None
    assert conn.lua.eval("#submissions") == 1
