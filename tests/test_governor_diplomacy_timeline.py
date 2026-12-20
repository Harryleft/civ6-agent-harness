"""Verify local Egypt branch receipts, without connecting to a live game."""
import json
from pathlib import Path

from test_power_timeline import frame
from test_trade_timeline import ledger, result


def check_city_attack(gn, go):
    attack = ["CITY_RANGE_ATTACK", "城市远程攻击"]
    for log, status, decision, plan, end, expected in [
        (gn, 295, 301, 311, 306, []), (go, 21, 15, 18, 24, [attack])
    ]:
        assert "local_actions=CITY_RANGE_ATTACK" in result(log[status])
        snapshot = frame(log, decision)
        assert snapshot["overview"]["turn"] == 232
        assert snapshot["blockers"] == json.loads(result(log[plan]))["sections"]["blockers"]["data"] == expected
        assert "No end-turn request was sent" in result(log[end])
    assert "- 城市远程攻击" in result(gn[298])
    assert "* 城市远程攻击" in result(go[9]) and "city list" in result(go[24])
    assert "pre_hp:19/100" in result(go[30]) and "Post-combat: UNIT_INFANTRY 1/100" in result(go[30])
    assert result(go[35]).startswith("LOCAL_READY") and "城市远程攻击" not in result(go[38])
    assert frame(go, 44)["blockers"] == []


def check_governors(gn, go, gp):
    assert "APPOINTED|GOVERNOR_THE_DEFENDER|spent:13" in result(gn[109])
    assert "CANNOT_PROMOTE" in result(gn[120])
    for log, n, old in [(gn, 112, True), (gn, 148, True), (gn, 238, True), (go, 12, False)]:
        text = result(log[n])
        assert "Governor Points: 0 available, 13 spent" in text and "assign_governor" in text
        for action in ("appoint_governor", "promote_governor"):
            assert (action in text) is old
    assert "ASSIGNED|GOVERNOR_THE_EDUCATOR" in result(go[89])
    assert "[owner:0, city:65536]" in result(gn[131])
    assert "GOVERNOR_UNCHANGED|GOVERNOR_THE_AMBASSADOR|target_owner:4,city:65536" in result(gn[134])
    countdown = [(gn, 131), (gn, 238), (go, 74), (go, 166), (gp, 44), (gp, 102)]
    for remaining, (log, n) in zip(range(5, -1, -1), countdown, strict=True):
        phase = f"{remaining} turn{'s' if remaining != 1 else ''} to establish" if remaining else "established"
        assert f"库马西 ({phase}) [owner:4, city:65536]" in result(log[n])
    assert "spent:1|effective_envoys:20->21" in result(gn[151])
    for n, balance, count in [(41, 8, 21), (99, 8, 46), (119, 7, 48), (133, 7, 22)]:
        envoys = frame(gp, n)["envoys"]
        kumasi, = [c for c in envoys["city_states"] if c["player_id"] == 4]
        assert (envoys["tokens_available"], kumasi["effective_envoys"]) == (balance, count)
    assert "remaining:7|spent:1|effective_envoys:46->48" in result(gp[108])
    assert "GOVERNOR_THE_AMBASSADOR|target_owner:0,city:262147" in result(gp[122])
    assert "remaining:6|spent:1|effective_envoys:22->23" in result(gp[136])
    assert "Envoy tokens available: 6" in result(gp[141]) and "23 effective envoys" in result(gp[141])


def check_spies(gp):
    agents = frame(gp, 41)["spies"]
    assert len(agents) == 2 and all("NEUTRALIZE_GOVERNOR" in a["available_ops"] for a in agents)
    assert "NEUTRALIZE_GOVERNOR|target:23,29" in result(gp[55])
    assert "NEUTRALIZE_GOVERNOR" not in result(gp[60]).split("id:2097165")[1]
    assert "CANNOT_ASSIGN_NEUTRALIZE_GOVERNOR" in result(gp[66])
    assert "FOMENT_UNREST|target:23,29" in result(gp[74])
    assert {(a["unit_id"], a["current_mission"], a["mission_end_turn"]) for a in frame(gp, 99)["spies"]} == {
        (2162699, "NEUTRALIZE_GOVERNOR", 239), (2097165, "FOMENT_UNREST", 239)}


def check_diplomacy(go, gq):
    for old, new, before, after, player in [(52, 56, 58, 62, 1), (109, 107, 115, 119, 1), (128, 130, 134, 139, 2)]:
        assert result(go[old]) == result(gq[new])
        assert result(go[before]) == result(gq[after]) == "OK:RESPONDED|SESSION_CLOSED"
        assert json.loads(go[before])["disposition"]["submitted"] is None
        event = json.loads(gq[after])
        assert event["disposition"]["submitted"] is True and event["disposition"]["status"] == "confirmed"
        data = event["result"]["structuredContent"]["outcome"]["data"]
        assert data["player_id"] == data["session_id"] == player and data["session_closed"] is True
    for n, code in [(113, "NOT_AVAILABLE"), (133, "DIALOGUE_TARGET_UNKNOWN")]:
        rejected = json.loads(gq[n])["disposition"]
        assert rejected["submitted"] is False and rejected["code"] == code
    assert result(gq[107]) == result(gq[116]) and result(gq[130]) == result(gq[136])
    assert "Turn 232 -> 233" in result(gq[70]) and "Turn 233 -> 234" in result(gq[163])


def capture():
    gn, go, gp, gq = [ledger(Path(".scratch/civ6"), tag) for tag in ("GN", "GO", "GP", "GQ")]
    check_city_attack(gn, go)
    check_governors(gn, go, gp)
    check_spies(gp)
    assert "AdvancedModesEgyptT232SpyGN" in result(gn[255]) and "363 -> 364" in result(gp[152])
    check_diplomacy(go, gq)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(gq[182]) and "363 -> 363" in result(gq[182])
    original, restored = frame(gn, 9), frame(gq, 187)
    # Only the two presentation changes from the city attack fix are expected.
    notice, = [n for n in original["notifications"] if n["type_name"] == "NOTIFICATION_CITY_RANGE_ATTACK"]
    assert notice["is_action_required"] is False and notice["resolution_hint"] is None
    notice.update(is_action_required=True, resolution_hint="city list")
    original["blockers"].insert(1, ["CITY_RANGE_ATTACK", "城市远程攻击"])
    assert len(original) == 18 and original == restored
    assert "6 available" in result(gq[190]) and "appoint_governor" in result(gq[190])
    assert "No pending diplomacy" in result(gq[193]) and not json.loads(gq[195])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified city attack, governors, envoys, concurrent missions, three dialogues and T231 restoration.")
