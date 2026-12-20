"""核对两个马里存档的原生外交和使者回执。仅按显式命令读取本地日志。"""
import json
from pathlib import Path

from test_power_timeline import frame
from test_trade_timeline import ledger, result


def mali(records, number, turn):
    report = json.loads(result(records[number]))
    assert report["identity"] == dict(civilization="mali", seed=-1000779520, player_id=0, turn=turn)
    assert report["status"] == "ready" and all(report["checks"].values())
    assert len(report["sections"]) == 17
    return {k: v["data"] for k, v in report["sections"].items()}


def details(raw):
    return json.loads(raw)["result"]["structuredContent"]["outcome"]["data"]


def check_contact(gv, gw):
    initial = mali(gv, 169, 182)
    assert initial == mali(gw, 6, 182) == mali(gw, 24, 182)
    assert len(initial["diplomacy"]) == 3 and all(c["has_met"] is False for c in initial["diplomacy"])
    assert result(gv[135]) == result(gv[159]) == result(gw[9]) == result(gw[19])
    assert "NOT_MET" in result(gv[144]) and "1\tfalse\tfalse\ttrue" in result(gv[150])
    assert "印度尼西亚" in result(gv[154]) and result(gv[154]).startswith("ACCEPTED|")
    assert "印度尼西亚" not in result(gw[13]) and details(gw[13])["reason"] == "NOT_MET"
    assert json.loads(gw[13])["disposition"]["submitted"] is False
    assert "No pending diplomacy" in result(gw[16])


def check_responses(gv, gw):
    assert mali(gv, 37, 247) == mali(gw, 35, 247)
    assert result(gv[74]) == result(gw[67]) == "REJECTED|西班牙 refused your embassy"
    assert "relationship_result" not in details(gv[74])
    for n, action, effect in [
        (45, "ALLIANCE_RESEARCH", "unchanged"), (51, "RESIDENT_EMBASSY", "unchanged"),
        (59, "MAKE_PEACE", "unchanged"), (67, "RESIDENT_EMBASSY", "rejected"),
        (116, "DECLARE_FRIENDSHIP", "rejected"), (128, "DENOUNCE", "accepted"),
        (140, "DENOUNCE", "unchanged"),
    ]:
        data = details(gw[n])
        assert data["diplomatic_action"] == action and data["relationship_result"] == effect
        assert data["submitted"] is (effect != "unchanged")
    assert "ALREADY_ALLIED" in result(gw[55]) and "INVALID" in result(gw[63])
    receipt, *steps = result(gw[78]).splitlines()
    action, target, civ, refused, _, gold, cost, after, present = receipt.split()
    assert (action, target, civ, refused, present) == ("RESIDENT_EMBASSY", "3", "CIVILIZATION_SPAIN", "true", "false")
    assert gold == after and float(cost) == 25
    assert sorted(s.split() for s in steps) == [[s, "true", "true"] for s in ("close", "request", "response1", "response2")]
    assert "UNFRIENDLY (-5)" in result(gw[124])
    assert "DENOUNCED (-14)" in result(gw[131]) == result(gw[143])
    spain, = [c for c in mali(gw, 146, 247)["diplomacy"] if c["player_id"] == 3]
    assert (spain["diplomatic_state"], spain["relationship_score"]) == ("DENOUNCED", -14)


def check_envoys(gv, gw):
    for a, b, left, change in [(89, 82, 14, "12->13"), (93, 86, 13, "13->14")]:
        assert result(gv[a]) == result(gw[b])
        assert f"remaining:{left}|spent:1|effective_envoys:{change}" in result(gw[b])
    assert result(gw[89]) == result(gw[96]) == result(gw[107]) == result(gv[119])
    for a, b in [(100, 93), (112, 100), (116, 104)]:
        assert json.loads(gv[a])["disposition"]["next_command"].startswith("help ")
        disposition = json.loads(gw[b])["disposition"]
        assert disposition["next_command"] == "city-state list" and disposition["submitted"] is False
    assert "TARGET_UNAVAILABLE" in result(gw[104]) and result(gw[104]).count("ENVOY_REFUSED") == 1
    assert mali(gv, 108, 247) == mali(gw, 112, 247)


def capture():
    gv, gw = [ledger(Path(".scratch/civ6"), tag) for tag in ("GV", "GW")]
    check_contact(gv, gw)
    check_responses(gv, gw)
    check_envoys(gv, gw)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(gw[154])
    assert len(frame(gv, 6)) == 18 and frame(gv, 6) == frame(gw, 159)
    assert "No pending diplomacy" in result(gw[162])
    for n in (3, 21, 32, 47, 72, 109, 121, 136, 148, 156, 164):
        assert not json.loads(gw[n])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified contact, diplomatic outcomes, envoy balances, and 18 restored sections.")
