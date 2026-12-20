"""Verify T231 plan changes against the local original game logs."""
import json
from pathlib import Path

from civ_api import planning
from test_trade_timeline import ledger, result


def check_recovery(gc, gd):
    for row in (gc[61], gc[75], gd[3], gd[17]):
        state = json.loads(row)["runtime"]
        request, = state["crash_recovery"]["requests"]
        assert request["journal_id"] == 25922 and not state["has_pending"]
    assert "OUTCOME_UNKNOWN" in result(gc[59])
    assert json.loads(gc[78])["plan"]["status"] == "optimal"
    assert json.loads(gd[9])["plan"]["status"] == "blocked"
    for n in (9, 12):
        assert json.loads(result(gd[n]))["pending"]["runtime_journal"]
    source = "AdvancedModesEgyptT231PairedGA"
    assert "UNREGISTERED_CHECKPOINT|" + source in result(gc[73])
    for row in (gc[14], gd[20]):
        assert f"Loaded {source}: egypt, seed 54122368, turn 231." in result(row)
    assert not json.loads(gd[22])["runtime"]["crash_recovery"]
    assert result(gd[25]).startswith("Turn 231/250")


def check_plan(row, item, new, kept=0, *, replay=True):
    report = json.loads(result(row))
    assert report["identity"] == dict(civilization="egypt", seed=54122368, player_id=0, turn=231)
    observed = json.loads(row)["plan"]
    prefs = dict(values={item: 10, "UNIT_BUILDER": 1}, replan=True, horizon=20)
    assert observed["preferences"] == prefs
    decisions = [d["choice"] for d in observed["first_decisions"]]
    kind = "UNIT" if item.startswith("UNIT_") else "BUILDING"
    assert decisions.count(f"produce:{kind}:{item}") == new
    assert decisions.count("keep:" + item) == kept
    assert decisions.count("produce:UNIT:UNIT_BUILDER") == 4 - new - kept
    assert observed["lower"] == observed["upper"] == 4 + 9*(new + kept)
    if replay:
        current = planning.optimize(report, preferences=prefs)
        assert current["first_decisions"] == observed["first_decisions"]
        assert current["lower"] == current["upper"] == observed["upper"]
    return observed["context"]


def check_slots(gc, ge, gf):
    trader, spy = "UNIT_TRADER", "UNIT_SPY"
    assert "0/2 active" in result(gc[31]) and "Idle (1)" in result(gc[31])
    check_plan(gc[34], trader, 4, replay=False)
    assert "PRODUCING|UNIT_TRADER" in result(gc[37]) and "CANNOT_START|UNIT_TRADER" in result(gc[45])
    check_plan(ge[12], trader, 1)
    assert "PRODUCING|UNIT_TRADER" in result(ge[21])
    check_plan(ge[24], trader, 0, 1)
    assert "PROJECT_ENHANCE_DISTRICT_CAMPUS" in result(ge[29])
    check_plan(ge[32], trader, 1)
    for rows, n, orders, refusal in [(ge, 9, (37, 45), 56), (gf, 9, (18, 26), 34)]:
        data = json.loads(result(rows[n]))["sections"]
        assert len(data["spies"]["data"]) == 3
        assert result(rows[15]).splitlines()[0].split() == ["231", "5", "0", "2"]
        assert all("PRODUCING|UNIT_SPY" in result(rows[i]) for i in orders)
        assert "CANNOT_PRODUCE|UNIT_SPY" in result(rows[refusal])
    check_plan(ge[18], spy, 3, replay=False)
    check_plan(ge[40], spy, 2, 1, replay=False)
    for n, kept in [(12, 0), (21, 1), (29, 2), (49, 0)]:
        check_plan(gf[n], spy, 2 - kept, kept)


def check_wonder(gf, gg):
    name = "BUILDING_TAJ_MAHAL"
    check_plan(gf[52], name, 2, replay=False)
    assert "MISSING_COORDS" in result(gf[66])
    assert "PRODUCING|" + name in result(gf[71])
    assert "CANNOT_PRODUCE|" + name in result(gf[79])
    check_plan(gg[9], name, 0, 1)
    check_plan(gg[17], name, 1)
    assert "PRODUCING|" + name in result(gg[20])
    check_plan(gg[25], name, 0, 1)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(gg[28])
    context = check_plan(gg[36], name, 0)
    assert context["wonder_sites_to_verify"] == {str(i): [name] for i in (65536, 131073, 196610)}
    before, after = [json.loads(result(row))["sections"] for row in (gf[9], gg[39])]
    for key in before:
        if not key.startswith("production_"):
            assert before[key]["data"] == after[key]["data"], key


def check_earlier_cases(ew, fk, fc, gk):
    # 408: the repair was originally reviewed by replay. FK166 is a second
    # live incident, with the warning about the unverified unit ID preserved.
    assert "cause unknown" in result(ew[572]) and "阿迪亚拉图" in result(ew[572])
    assert "NOTIFICATION_SPY_KILLED" in result(ew[599])
    after = json.loads(result(fk[174]))["sections"]
    death, = [n for n in after["notifications"]["data"] if n["type_name"] == "NOTIFICATION_SPY_KILLED"]
    assert (death["turn"], death["x"], death["y"]) == (232, 17, 32)
    assert all(s["unit_id"] != 1769472 for s in after["spies"]["data"])
    message, = [line for line in result(fk[166]).splitlines() if "id:1769472" in line]
    assert "阿梅斯" in message and death["summary"] in message
    assert "NOTIFICATION_SPY_KILLED (unit ID unverified)" in message and "(17,32)" in message
    # 445: CanStartOperation accepts both locations. Only the fixed build
    # was asked to submit these coordinates. Do not infer an old submission.
    assert "start_9\ttrue" in result(fc[160]) and "wonderDistrict\t10,9" in result(fc[160])
    assert result(gk[44]) == result(gk[54]) == result(gk[62])
    assert "start_9\ttrue" in result(gk[44]) and "wonderDistrict\t10\t9" in result(gk[44])
    for seq in (49, 57):
        assert "ALREADY_PLACED" in result(gk[seq])
        assert json.loads(gk[seq])["disposition"]["submitted"] is False


if __name__ == "__main__":
    gc, gd, ge, gf, gg = (ledger(Path(".scratch/civ6"), k) for k in ("GC", "GD", "GE", "GF", "GG"))
    check_recovery(gc, gd)
    check_slots(gc, ge, gf)
    check_wonder(gf, gg)
    check_earlier_cases(*(ledger(Path(".scratch/civ6"), k) for k in ("EW", "FK", "FC", "GK")))
    print("Verified recovery, production limits and wonder placement on T231.")
