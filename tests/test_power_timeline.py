"""Replay Egypt's industrial project, vote, escape branches and final score screen."""
import json
from pathlib import Path

from test_trade_timeline import ledger, result


def frame(records, n):
    report = json.loads(result(records[n]))
    assert report["status"] == "ready" and all(report["checks"].values())
    data = {k: v["data"] for k, v in report["sections"].items()}
    overview = data["overview"]
    assert report["identity"] == dict(civilization="egypt", seed=54122368, player_id=0, turn=overview["turn"])
    assert data["congress"]["favor"] == overview["diplomatic_favor"]
    assert len(data["cities"]["cities"]) == 4
    return data


def city(data, identifier):
    found, = [c for c in data["cities"]["cities"] if c["city_id"] == identifier]
    return found


def check_power(data, raw):
    head, *rows = result(raw).splitlines()
    assert head.split() == [str(data["overview"]["turn"]), "0"]
    assert len({row.split()[0] for row in rows}) == len(rows) == 4
    for row in rows:
        key, free, temporary, required, full, project = row.split()
        assert full in {"true", "false"} and project in {"true", "false"}
        assert city(data, int(key))["power"] == dict(
            free=float(free), temporary=float(temporary), required=float(required),
            fully_powered=full == "true", by_project=project == "true")


def check_project_and_council(fn, fo, fp, fq):
    assert "196610\t0\t0\t2\tfalse\tfalse" in result(fn[145])
    assert result(fn[168]) == result(fo[13])
    phases = [frame(fo, n) for n in (7, 19, 28, 37)]
    check_power(phases[0], fo[13])
    assert [city(p, 196610)["power"]["by_project"] for p in phases] == [True, False, False, False]
    assert {city(p, 65536)["currently_building"] for p in phases} == {"UNIT_SPY"}
    assert [city(p, 65536)["production_turns_left"] for p in phases] == [2, 3, 2, 2]
    assert [next(c["access_level"] for c in frame(fo, n)["diplomacy"] if c["player_id"] == 1)
            for n in (129, 142)] == [1, 2]
    assert "NO_CURRENT_IDLE_REMINDER" in result(fo[279])
    assert result(fo[290]).split()[:5] == ["241", "false", "14", "8", "1243472837"]
    assert result(fp[14]) == "GOVERNOR_TITLES_KEPT|remaining:6|titles_spent:0"
    assert result(fp[22]).split()[:5] == ["241", "true", "14", "8", "0"]
    congress = frame(fp, 177)["congress"]
    votes = congress["vote_review"]
    assert [v["observed"] for v in votes] == [[2, 7], [2, 3], [1, 8]]
    assert all(v["status"] == "RECORDED" and v["observed"] == v["expected"] for v in votes)
    facts = congress["review_facts"]
    assert [v["status"] for v in facts if v["kind"] == "target"] == ["MATCH"] * 3
    debit, = [v for v in facts if v["kind"] == "debit"]
    assert debit["status"] == "UNKNOWN"
    assert debit["data"] == dict(planned=208, before=209, after=None, observed_debit=None)
    check_power(frame(fp, 262), fp[265])
    check_power(frame(fq, 276), fq[279])
    check_power(frame(fq, 320), fq[326])
    assert result(fq[298]) == result(fq[279])
    assert city(frame(fq, 320), 196610)["power"]["by_project"]


def check_escape(fp, fq):
    # This name is unique only within these snapshots. Unit IDs change in transit.
    def spy(data):
        found, = [s for s in data["spies"] if s["name"] == "巴希蒂"]
        return found

    baseline = frame(fq, 18)
    original = frame(fp, 364)
    assert {k for k in baseline if baseline[k] != original[k]} == {"overview", "victory"}
    assert spy(baseline)["unit_id"] == 2228224 and spy(baseline)["is_escaping"]
    assert baseline["envoys"]["tokens_available"] == 12
    assert baseline["envoys"]["city_states"][0]["effective_envoys"] == 44
    reference = frame(fq, 42)
    for load, before, send, escape, after, route, due in (
            (10, 18, 27, 34, 42, "HARBOR", 248),
            (48, 56, 59, 66, 74, "CITY_CENTER", 250),
            (80, 88, 91, 98, 106, "AERODROME", 247)):
        assert "Loaded AdvancedModesEgyptT246EscapeFP" in result(fq[load])
        assert frame(fq, before) == baseline
        assert result(fq[send]) == "ENVOY_SENT|player:4|remaining:11|spent:1|effective_envoys:44->46"
        assert result(fq[escape]).startswith(f"ESCAPE_ROUTE_CONFIRMED|spy:2228224|DISTRICT_{route}|entity:removed_event|")
        data = frame(fq, after)
        assert data["envoys"]["tokens_available"] == 11
        assert data["envoys"]["city_states"][0]["effective_envoys"] == 46
        moving = spy(data)
        assert moving["unit_id"] is None and moving["status"] == "in_transit" and moving["return_turn"] == due
        assert {k for k in reference if reference[k] != data[k]} <= {"notifications", "spies"}
    arrived = spy(frame(fq, 137))
    assert (arrived["unit_id"], arrived["xp"], arrived["city_name"]) == (2293760, 15, "亚历山大")


def check_terminal(fq, fr):
    before, after = frame(fq, 364), frame(fr, 7)
    assert {k for k in before if before[k] != after[k]} == {"notifications", "cities", "blockers"}
    assert after["outcome"]["is_defeat"] and after["outcome"]["victory_type"] == "VICTORY_SCORE"
    assert len(before["blockers"]) == 2 and after["blockers"] == []
    assert sum(n["is_action_required"] for n in before["notifications"]) == 4
    assert len(after["notifications"]) == 9
    for old, new in zip(before["notifications"], after["notifications"], strict=True):
        assert new == dict(old, game_over=True, is_action_required=False, resolution_hint=None)
    assert any(c["attack_targets"] for c in before["cities"]["cities"])
    for old in before["cities"]["cities"]:
        assert city(after, old["city_id"]) == dict(old, game_over=True, attack_targets=[])
    assert "Action Required" in result(fq[367]) and "Action Required" not in result(fr[10])
    for hint in ("TARGET TILE", "check city production", "check builder eligibility"):
        assert hint in result(fq[373]) and hint not in result(fr[13])


if __name__ == "__main__":
    fn, fo, fp, fq, fr = [ledger(Path(".scratch/civ6"), "F" + key) for key in "NOPQR"]
    check_project_and_council(fn, fo, fp, fq)
    check_escape(fp, fq)
    check_terminal(fq, fr)
    print("Verified Egypt T236–251 power, titles, diplomatic access, votes, envoys, escape branches and terminal views.")
