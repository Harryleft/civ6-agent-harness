"""Cross-check player evidence using the recorded CL260 Russia and Scotland panel."""
import json

import pytest

from civ_api import parse_diplomacy_response
from test_domain_batch import sample


def contacts():
    return json.loads(sample()["diplomacy"][0].split("|", 1)[1])["rows"]


def read(rows):
    return parse_diplomacy_response(["DIPLOMACY_JSON|" + json.dumps(
        dict(schema_version=2, row_count=len(rows), rows=rows))])


def row(rows, tag, player):
    found, = (entry for entry in rows if entry[:2] == [tag, player])
    return found


@pytest.mark.parametrize("tag,player,index,value", [
    ("CIV", 1, 10, True),        # Embassy already present, same action offered.
    ("CIV", 1, 6, "WAR"),       # No bilateral war.
    ("CIV", 2, 6, "NEUTRAL"),   # A research alliance remains on the child row.
    ("ALLIANCE", 2, 2, " "),    # A blank type would be displayed as an alliance.
])
def test_contact_and_its_details_must_describe_the_same_relation(tag, player, index, value):
    rows = contacts()
    assert len(read(rows)) == 3
    row(rows, tag, player)[index] = value
    with pytest.raises(ValueError):
        read(rows)


def test_counted_diplomacy_frame_cannot_omit_a_met_players_city_census():
    rows = contacts()
    rows.remove(row(rows, "CIVCITIES", 1))
    with pytest.raises(ValueError):
        read(rows)


def test_local_defensive_pact_cannot_survive_war_with_its_counterpart():
    rows = contacts()
    rows.remove(row(rows, "ALLIANCE", 2))
    row(rows, "CIV", 2)[5:7] = [True, "WAR"]
    with pytest.raises(ValueError):
        read(rows)
    rows.remove(["PACT", 2, "DEFENSIVE"])
    # Russia's independent defensive pact with Scotland may remain in force.
    assert read(rows)[1].defensive_pacts == [1]


@pytest.mark.parametrize("action", ["ALLIANCE_RESEARCH", "ALLIANCE_MILITARY"])
def test_typed_alliance_requires_the_friendship_used_by_native_eligibility(action):
    rows = contacts()
    row(rows, "ACTIONS", 1)[2] = [action]
    with pytest.raises(ValueError):
        read(rows)
    row(rows, "CIV", 1)[6] = "DECLARED_FRIEND"
    assert read(rows)[0].available_actions == [action]


@pytest.mark.parametrize("action", ["DECLARE_FORMAL_WAR", "DECLARE_SURPRISE_WAR"])
def test_a_new_declaration_cannot_be_offered_against_an_ally(action):
    rows = contacts()
    rows.append(["ACTIONS", 2, [action]])
    with pytest.raises(ValueError):
        read(rows)


def historical_panels(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from historical_panels(item)
    elif isinstance(value, str):
        for line in value.splitlines():
            if line.startswith("DIPLOMACY_JSON|"):
                yield line


def incompatible_rows(rows):
    # Preserve the outer row count and all unrelated participants. For a
    # missing census, recompute the envelope count so framing alone won't help.
    for i, raw in enumerate(rows):
        if raw[0] == "CIVCITIES":
            yield "census", rows[:i] + rows[i+1:]
        elif raw[0] == "ALLIANCE":
            yield "alliance", rows[:i] + [[*raw[:2], "", raw[3]]] + rows[i+1:]
        elif raw[0] == "CIV" and raw[4]:
            player = raw[1]
            without = [r for r in rows if r[:2] != ["ACTIONS", player]]
            if raw[10]:
                yield "embassy", without + [["ACTIONS", player, ["RESIDENT_EMBASSY"]]]
            if raw[6] != "DECLARED_FRIEND":
                yield "friendship", without + [["ACTIONS", player, ["ALLIANCE_RESEARCH"]]]
            if raw[6] in ("ALLIED", "DECLARED_FRIEND"):
                yield "declaration", without + [["ACTIONS", player, ["DECLARE_SURPRISE_WAR"]]]
            if raw[5]:
                yield "pact", without + [["PACT", player, "DEFENSIVE"]]
            elif raw[6] != "ALLIED":
                yield "war", rows[:i] + [[*raw[:6], "WAR", *raw[7:]]] + rows[i+1:]


def sweep():
    from collections import Counter
    from time import perf_counter
    from test_domain_batch import SAMPLE

    start = perf_counter()
    totals = Counter()
    for path in sorted(SAMPLE.parent.glob("*.json")):
        for line in historical_panels(json.loads(path.read_text(encoding="utf-8"))):
            rows = json.loads(line.split("|", 1)[1])["rows"]
            original = parse_diplomacy_response([line])
            assert read(rows) == original
            totals["original"] += 1
            for case, mutated in incompatible_rows(rows):
                with pytest.raises(ValueError):
                    read(mutated)
                totals[case] += 1
    print(dict(totals), f"{perf_counter()-start:.3f} s")
    assert totals["original"] >= 344 and len(totals) == 8


def verify_live_actions():
    from pathlib import Path
    from test_trade_timeline import ledger, result

    gg, gh, gi, gj, gk = (ledger(Path(".scratch/civ6"), k) for k in ("GG", "GH", "GI", "GJ", "GK"))
    assert "Declare War" in result(gg[57]) and "Resident Embassy" in result(gg[57])
    for before, after in [(gg[62], gi[9]), (gg[76], gi[12])]:
        old, new = [json.loads(r)["disposition"] for r in (before, after)]
        assert old["code"] == new["code"] == "UNSUPPORTED_DIPLOMATIC_ACTION"
        assert old["submitted"] is None and new["submitted"] is False
        assert new["status"] == "not_submitted" and new["next_command"] == "diplomacy list"
    assert result(gg[70]) == result(gh[15])
    native = {k: flags for k, *flags in map(str.split, result(gh[15]).splitlines())}
    assert native["DIPLOACTION_DECLARE_FORMAL_WAR"] == ["true", "true", "false"]
    assert "RESIDENT_EMBASSY" in result(gh[9]) and "DECLARE_WAR" not in result(gh[9])
    assert result(gh[9]) == result(gj[9])
    assert result(gh[18]).startswith("REJECTED|") and json.loads(gh[18])["disposition"]["submitted"]
    assert "CANNOT_DECLARE_WAR" in result(gh[35]) and json.loads(gh[35])["disposition"]["submitted"] is False
    assert result(gh[23]) == result(gh[40]) == result(gi[17]) == result(gj[15]) == "No pending diplomacy sessions."
    for raw in (gh[12], gh[43], gj[12], gk[33]):
        report = json.loads(result(raw))
        assert report["status"] == "ready" and report["identity"]["turn"] == 231
        assert report["sections"]["overview"]["data"]["gold"] == 238.50390625
        for civ in report["sections"]["diplomacy"]["data"]:
            assert not civ["is_at_war"] and not civ["has_embassy"]
            for action in ("DECLARE_FORMAL_WAR", "DECLARE_SURPRISE_WAR", "DECLARE_HOLY_WAR"):
                expected = native["DIPLOACTION_" + action][civ["player_id"]-1] == "true"
                assert (action in civ["available_actions"]) == expected

    assert "refused your friendship" in result(gj[28])
    assert json.loads(gj[39])["disposition"]["submitted"] is True
    assert result(gj[39]) == result(gj[66])
    for raw in (gj[66], gk[12]):
        assert json.loads(raw)["disposition"]["submitted"] is False
        assert json.loads(raw)["result"]["structuredContent"]["outcome"]["data"]["noop"]
    assert "No new request submitted" in result(gk[12])
    assert all(json.loads(gj[n])["disposition"]["status"] == "not_submitted" for n in (56, 61))
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(gk[25])
    before, changed, repeated, restored = [
        {k: v["data"] for k, v in json.loads(result(raw))["sections"].items()}
        for raw in (gj[12], gj[53], gk[20], gk[33])]
    assert changed["diplomacy"] == repeated["diplomacy"]
    assert [next(c["relationship_score"] for c in frame["diplomacy"] if c["player_id"] == 3)
            for frame in (before, changed, restored)] == [-18, -27, -18]
    assert before == restored and len(restored) == 18
    assert result(gk[36]) == "No pending diplomacy sessions."
    assert not json.loads(gk[41])["runtime"]["has_pending"]


if __name__ == "__main__":
    sweep()
    verify_live_actions()
    print("Verified GG-GK diplomacy reports, native refusals and idle sessions.")


@pytest.mark.parametrize("action", ["DECLARE_FRIENDSHIP", "OPEN_BORDERS", "RESIDENT_EMBASSY",
                                     "DIPLOMATIC_DELEGATION", "DENOUNCE"])
def test_peacetime_actions_are_not_valid_wartime_advice(action):
    rows = contacts()
    row(rows, "CIV", 1)[5:7] = [True, "WAR"]
    row(rows, "ACTIONS", 1)[2] = [action]
    with pytest.raises(ValueError):
        read(rows)


@pytest.mark.parametrize("state", ["DECLARED_FRIEND", "ALLIED"])
def test_war_cannot_coexist_with_friendship_even_without_an_alliance_record(state):
    rows = contacts()
    row(rows, "CIV", 1)[5:7] = [True, state]
    rows.remove(row(rows, "ACTIONS", 1))
    with pytest.raises(ValueError):
        read(rows)


@pytest.mark.parametrize("amount,direction", [(-100, "theirs against us"), (100, "ours against them")])
def test_diplomatic_report_keeps_grievance_direction(amount, direction):
    from civ_api import narrate_diplomacy
    rows = contacts()
    row(rows, "CIV", 1)[7] = amount
    text = narrate_diplomacy(read(rows))
    assert f"Grievances ({direction}): 100" in text
    assert "Diplomatic visibility: 1" in text
