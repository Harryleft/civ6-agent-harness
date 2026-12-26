"""Cross-domain contradictions injected into the real FH172 decision frame."""
import asyncio
import json

import pytest

from civ_api import GameState, server
from test_decision_context import Conn
from test_domain_batch import SAMPLE
from test_server import make_ctx

SOURCE = SAMPLE.with_name("decision-egypt.json")
SELECT = ["diplomacy", "trade", "spies", "envoys", "congress"]
CITIES = [65536, 131073]


class Egypt(Conn):
    def __init__(self):
        super().__init__(json.loads(SOURCE.read_text(encoding="utf-8"))["rows"])
        self.tail = ["ACTION_SCOPE|CIVILIZATION_EGYPT|54122368|215|0"]
        self.core = self.rows[self.rows.index("DECISION_BEGIN|envoys")+1:self.rows.index("DECISION_END|envoys")]

    async def execute_write(self, query, timeout=None):
        if "DECISION_BEGIN|" in query:
            return await super().execute_write(query, timeout)
        assert "ACTION_SCOPE|" in query
        self.calls.append("scope")
        start = self.rows.index("DECISION_BEGIN|envoys") + 1
        return self.rows[start:self.rows.index("DECISION_END|envoys")] + self.tail

    async def execute_read(self, query, timeout=None):
        assert "coreScope" in query
        self.calls.append("core")
        return self.core

    def edit(self, prefix, tag, column, value, index=0):
        i = next(i for i, row in enumerate(self.rows) if row.startswith(prefix + "|"))
        frame = json.loads(self.rows[i].split("|", 1)[1])
        row = [r for r in frame["rows"] if r[0] == tag][index]
        row[column] = value
        self.rows[i] = prefix + "|" + json.dumps(frame)

    def read(self, include=SELECT):
        return asyncio.run(GameState(self).get_decision_context(include, CITIES, view="structured"))

    def old_sections(self):
        del self.rows[self.rows.index("DECISION_BEGIN|spies"):self.rows.index("DECISION_END|congress")+1]
        return self.read(["diplomacy", "trade"])


@pytest.mark.parametrize("tag,column,value", [
    ("OVERVIEW", 17, 38), ("OVERVIEW", 5, 111), ("OVERVIEW", 9, 33),
    ("OVERVIEW", 12, 4.9), ("OVERVIEW", 13, 11.1), ("OVERVIEW", 15, 95.7),
    ("OVERVIEW", 16, "3"), ("OVERVIEW", 18, 40), ("IDENTITY", 1, "0"),
])
def test_inconsistent_overview_does_not_certify_a_decision(tag, column, value):
    conn = Egypt()
    conn.edit("OVERVIEW_JSON", tag, column, value)
    assert conn.old_sections()["status"] == "unknown"


def test_quote_for_current_order_must_agree_with_the_city():
    conn = Egypt()
    conn.rows[conn.rows.index("UNIT|UNIT_SPY|150|10|-1")] = "UNIT|UNIT_SPY|150|22|-1"
    assert conn.old_sections()["sections"]["production_65536"]["status"] == "unknown"


@pytest.mark.parametrize("tag,column,value", [
    ("UNIT", 2, 42), ("UNIT", 1, 0), ("UNIT", 9, 101),
    ("UNIT", 7, -1), ("UNIT", 13, -2), ("UNIT", 5, -9999),
])
def test_invalid_map_unit_in_decision(tag, column, value):
    conn = Egypt()
    conn.edit("UNITS_JSON", tag, column, value)
    assert conn.old_sections()["sections"]["units"]["status"] == "unknown"


@pytest.mark.parametrize("damage", ["result", "scope"])
def test_unverified_outcome_or_world_cannot_offer_ready_actions(damage):
    conn = Egypt()
    if damage == "result":
        conn.rows.remove(next(r for r in conn.rows if r.startswith("GAME_OVER|")))
    else:
        conn.rows[-1] = conn.rows[-1].replace("215", "216")
    report = conn.old_sections()
    assert report["status"] == "unknown"
    for key in ("units", "diplomacy", "production_65536", "trade"):
        assert report["sections"][key]["status"] == "unknown"
        assert "data" not in report["sections"][key]


def test_decision_tool_binds_all_domains_and_keeps_core_readback():
    conn = Egypt()
    report = json.loads(asyncio.run(server.get_decision_context(
        make_ctx(game=GameState(conn)), include=SELECT, city_ids=CITIES, view="structured")))
    assert report["status"] == "ready"
    assert len(conn.calls) == 3 and conn.calls[1:] == ["core", "scope"]
    sections = report["sections"]
    assert sections["spies"]["data"][0]["mission_end_turn"] == 221
    assert sections["envoys"]["data"]["city_states"][0]["suzerain_id"] == 1
    assert sections["congress"]["data"]["favor"] == 95
    assert sections["production_65536"]["status"] == "ready"


@pytest.mark.parametrize("prefix,tag,column,value,section", [
    ("SPY_JSON", "SPY_OWNER", 1, 2, "spies"),
    ("SPY_JSON", "SPY", 1, 1638411, "spies"),
    ("SPY_JSON", "SPY", 3, 15, "spies"),
    ("WC_STATUS", "WC_STATUS", 3, 96, "congress"),
    ("DIPLOMACY_JSON", "CIV", 2, "Other", "envoys"),
])
def test_contradictory_decision_section_cannot_be_used(prefix, tag, column, value, section):
    conn = Egypt()
    conn.edit(prefix, tag, column, value)
    report = conn.read()
    assert report["status"] == "unknown"
    assert report["sections"][section]["status"] == "unknown"
    assert "data" not in report["sections"][section]


def test_congress_phase_must_belong_to_the_current_turn():
    conn = Egypt()
    i = next(i for i, l in enumerate(conn.rows) if l.startswith("WC_PHASE|"))
    conn.rows[i] = conn.rows[i].replace("|215|", "|214|")
    assert conn.read()["sections"]["congress"]["status"] == "unknown"


def test_stale_ui_wallet_never_reenables_envoy_action():
    conn = Egypt()
    conn.core[0] = "TOKENS|16"
    status = conn.read()["sections"]["envoys"]["data"]
    assert status["tokens_available"] == 16 and status["city_states"][0]["can_send_envoy"] is None


def test_late_victory_invalidates_all_bundled_actions():
    conn = Egypt()
    conn.tail.append("GAMEPLAY_FINAL")
    report = conn.read()
    assert report["status"] == "unknown"
    for name in ("envoys", "spies", "congress", "diplomacy", "production_65536"):
        assert report["sections"][name]["status"] == "unknown"


@pytest.mark.parametrize("tag,column,value", [
    ("RANK", 1, 0), ("RANK", 1, 2), ("RANK", 3, 36.7),
    ("EXPLORE", 1, 1892), ("RELSLOTS", 1, -1),
    ("ERA", 3, 41), ("MAXTURNS", 1, -5), ("SPEED", 3, 0),
    ("VENABLED", 1, "VICTORY_SCORE"),
    ("UNITBREAKDOWN", 1, ["间谍:2", "间谍:1"]),
    ("UNITBREAKDOWN", 1, ["间谍:12"]), ("UNITBREAKDOWN", 2, True),
])
def test_invalid_strategic_facts_in_real_frame(tag, column, value):
    conn = Egypt()
    conn.edit("OVERVIEW_JSON", tag, column, value)
    assert conn.old_sections()["sections"]["overview"]["status"] == "unknown"


def test_foreign_city_must_not_publish_its_production_as_ours():
    conn = Egypt()
    conn.edit("CITY_JSON", "CITYFACTS", 2, 1)
    assert "data" not in conn.old_sections()["sections"]["production_65536"]


def test_same_slot_from_two_unit_generations_is_not_a_map_roster():
    conn = Egypt()
    conn.edit("UNITS_JSON", "UNIT", 1, 1179649 + 65536, 1)
    conn.edit("UNITS_JSON", "UNIT", 2, 1, 1)
    assert "data" not in conn.old_sections()["sections"]["units"]


def test_failed_envoy_tail_invalidates_actions_from_earlier_frame():
    conn = Egypt()
    conn.tail[0] = conn.tail[0].replace("|215|", "|216|")
    report = conn.read()
    for name in ("envoys", "spies", "congress", "diplomacy", "production_65536"):
        assert "data" not in report["sections"][name]


def test_terminal_frame_preserves_history_without_offering_current_actions():
    conn = Egypt()
    idx = next(i for i, s in enumerate(conn.rows) if s.startswith("GAME_OVER|"))
    conn.rows[idx] = "GAME_OVER|" + json.dumps(dict(schema_version=1, rows=[
        ["GAME_OVER", "DEFEAT", "China", "VICTORY_SCORE", "alive", "Qin", 1]]))
    conn.tail.append("GAMEPLAY_FINAL")
    report = conn.read()
    assert report["status"] == "ready"
    sections = report["sections"]
    assert sections["blockers"]["data"] == []
    notices = sections["notifications"]["data"]
    assert notices and all(n["game_over"] and not n["is_action_required"] and not n["resolution_hint"] for n in notices)
    assert all(c["game_over"] and not c["attack_targets"] for c in sections["cities"]["data"]["cities"])
    assert sections["spies"]["data"][0]["game_over"]
    assert not sections["envoys"]["data"]["city_states"][0]["can_send_envoy"]
    assert sections["congress"]["data"]["vote_cost_status"] == "GAME_OVER"
    assert not any(v["can_produce"] for v in sections["production_65536"]["data"])


@pytest.mark.parametrize("column,value", [(2, "日内瓦"), (3, "Scientific"), (8, "131072")])
def test_same_envoy_totals_do_not_transfer_permission_between_recipients(column, value):
    conn = Egypt()
    fields = conn.core[1].split("|")
    fields[column] = value
    conn.core[1] = "|".join(fields)
    city, = conn.read()["sections"]["envoys"]["data"]["city_states"]
    assert city["effective_envoys"] == 9 and city["can_send_envoy"] is None


@pytest.mark.parametrize("column,value", [(1, 6), (2, "巴西")])
def test_ranking_and_diplomacy_must_agree_on_known_players(column, value):
    conn = Egypt()
    conn.edit("OVERVIEW_JSON", "RANK", column, value)
    report = conn.read()
    for section in ("diplomacy", "envoys"):
        assert "data" not in report["sections"][section]


@pytest.mark.parametrize("recipient,suzerain", [(0, 1), (3, 1), (4, 6)])
def test_envoy_only_still_checks_major_slots_and_contact_with_suzerain(recipient, suzerain):
    conn = Egypt()
    conn.core[1] = f"CS|{recipient}|库马西|Cultural|9|{suzerain}|中国|1|65536"
    for section in ("diplomacy", "trade", "spies", "congress"):
        del conn.rows[conn.rows.index(f"DECISION_BEGIN|{section}"):conn.rows.index(f"DECISION_END|{section}")+1]
    assert "data" not in conn.read(["envoys"])["sections"]["envoys"]


def test_hidden_capital_or_unmet_ruler_does_not_prove_a_recipient_change():
    conn = Egypt()
    row = "CS|4|库马西|Cultural|9|?|Unmet Civilization|1|"
    conn.core[1] = row
    conn.rows[conn.rows.index("DECISION_BEGIN|envoys")+2] = row + "65536"
    city, = conn.read()["sections"]["envoys"]["data"]["city_states"]
    assert city["suzerain_id"] is None and city["can_send_envoy"] is True


def test_contact_conflict_cannot_bypass_the_final_world_check():
    conn = Egypt()
    conn.edit("OVERVIEW_JSON", "RANK", 1, 6)
    conn.tail.append("GAMEPLAY_FINAL")
    sections = conn.read()["sections"]
    for key in ("spies", "production_65536", "congress"):
        assert "data" not in sections[key]


@pytest.mark.parametrize("domain,tag,column,value,index", [
    ("DIPLOMACY_JSON", "MILITARY", 2, 514, 0),
    ("DIPLOMACY_JSON", "CIVCITIES", 2, 6, 0),
    ("VICTORY_JSON", "PLAYER", 8, 475, 0),
    ("VICTORY_JSON", "PLAYER", 14, 5, 0),
    ("VICTORY_JSON", "PLAYER", 3, 355, 0),
    ("OVERVIEW_JSON", "RANK", 3, 368, 0),
])
def test_conflicting_standings_are_not_ready_for_planning(domain, tag, column, value, index):
    conn = Egypt()
    conn.edit(domain, tag, column, value, index)
    report = conn.read()
    assert report["status"] == "unknown" and not report["checks"]["victory_scope"]
    for key in ("victory", "diplomacy", "envoys"):
        assert "data" not in report["sections"][key]


def test_scandal_cannot_be_reported_in_a_major_players_city():
    conn = Egypt()
    for column, value in [(3, 40), (4, 28), (8, "Foreign City"), (9, 1), (11, "FABRICATE_SCANDAL")]:
        conn.edit("SPY_JSON", "SPY", column, value)
    rows = json.loads(next(r for r in conn.rows if r.startswith("UNITS_JSON|")).split("|", 1)[1])["rows"]
    index = [r[1] for r in rows if r[0] == "UNIT"].index(1572875)
    conn.edit("UNITS_JSON", "UNIT", 5, 40, index)
    conn.edit("UNITS_JSON", "UNIT", 6, 28, index)
    report = conn.read()
    assert "Fabricate scandal" in report["sections"]["spies"]["error"]
