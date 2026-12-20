"""Check the two T231 war branches against local native observations and decision frames."""
import json
from pathlib import Path

from civ_api import planning
from test_power_timeline import frame
from test_relationship_timeline import details
from test_trade_timeline import ledger, result


def check(root):
    hu, hv = (ledger(root, key) for key in ("HU", "HV"))

    def delta(a, b):
        return planning.read_pair(root / "AdvancedSeven-20261212-HV/debug.jsonl", a, b)[1]

    for a, b in [(6, 6), (29, 21), (43, 35), (65, 60), (93, 69), (114, 90),
                 (122, 102), (122, 118), (178, 217), (197, 240)]:
        old, new = frame(hu, a), frame(hv, b)
        for cs in new["envoys"]["city_states"]:
            assert type(cs.pop("is_at_war")) is bool
        assert len(new) == 18 and old == new
    assert frame(hu, 6) == frame(hu, 178) == frame(hu, 233)
    assert frame(hv, 6) == frame(hv, 217) == frame(hv, 323)
    assert result(hu[15]) == result(hv[15]) == result(hv[220]) == result(hv[332])
    assert "pact=true/true" in result(hv[15])
    for before, after, dialogue, target, extra, minors in [
        (32, 24, 29, 2, [3], [5, 7, 8]), (186, 229, 234, 3, [2], [5, 7, 8]),
        (None, 279, 284, 1, [], [6, 9]),
    ]:
        if before:
            assert "additional_war_opponents" not in details(hu[before])
            assert not json.loads(hu[before])["disposition"]["next_command"]
        data = details(hv[after])
        assert data["entity"] == ["player", target] and data["relationship_result"] == "war_declared"
        assert data["additional_war_opponents"] == extra and data["newly_met_war_opponents"] == minors
        assert json.loads(hv[after])["disposition"]["next_command"] == "diplomacy pending"
        assert f"session {data['open_session_id']}, player {target}" in result(hv[dialogue])
    for old, current, text, raw, readings, amounts in [
        (40, 32, 35, 71, 38, (100, 12)), (194, 237, 240, 200, 243, (75, 150)),
    ]:
        # HU71 followed EXIT, while HV38 preceded it. HU46 recorded the
        # same dialogue before EXIT but covered only players 1 through 4.
        if raw == 71:
            assert result(hu[46]).splitlines()[:5] == result(hv[38]).splitlines()[:5]
            assert result(hu[71]) == result(hv[38]).replace("session=2", "session=nil")
        else:
            assert result(hu[raw]) == result(hv[readings])
        assert "grievances" not in result(hu[old]).lower()
        d = frame(hv, text)
        assert {c["player_id"] for c in d["envoys"]["city_states"] if c["is_at_war"]} == {5, 7, 8}
        for pid, value in enumerate(amounts, 2):
            assert f"id={pid} war=true/true us_against_them=-{value} them_against_us={value} " in result(hv[readings])
            assert f"Grievances (theirs against us): {value}" in result(hv[current])
            assert next(c["grievances"] for c in d["diplomacy"] if c["player_id"] == pid) == -value
    assert set(delta(21, 35)["diplomacy"]["players"]) == {"2", "3"}
    assert "AT WAR" not in result(hu[74]) and result(hv[49]).count("AT WAR") == 3
    assert "spent:1|effective_envoys:0->2" in result(hv[63])
    assert "AT WAR" in result(hv[66]).split("阿尔马")[1].splitlines()[0]
    tie = delta(69, 90)["envoys"]["city_states"]["5"]
    assert tie["suzerain_id"] == [2, -1] and tie["is_at_war"] == [True, False]
    assert "id=5 war=false/false" in result(hv[93]) and "id=5 war=false/false" in result(hv[107])
    assert "8 effective envoys [at peace] (Suzerain: 埃及)" in result(hv[99])
    assert "NATIVE_REFUSED_AFTER_ENTRY" in result(hu[140]) and "REQUEST_NOT_RETURNED" in result(hu[162])
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(hu[170])
    assert details(hv[110])["reason"] == "MAJOR_CIV_REQUIRED"
    assert json.loads(hv[110])["disposition"]["submitted"] is False
    assert "No pending diplomacy" in result(hv[115])
    assert delta(144, 155)["envoys"] == {"can_keep_envoys": [True, False]}
    assert "remaining:2|spent:0" in result(hv[147])
    assert "HistoricMoments" in result(hv[161]) and json.loads(result(hv[166]))["status"] == "blocked"
    assert "Turn 231 -> 232" in result(hv[184]) and "NOTIFICATION_SPY_KILLED" in result(hv[184])
    assert "player 1=19" in result(hv[195]) and "Spies (2)" in result(hv[198])
    for x, y in [(209, 254), (212, 257)]:
        assert "already satisfies DECLARE_" in result(hu[x]) and "type not verified" in result(hv[y])
        assert not details(hv[y])["submitted"] and details(hv[y])["noop"]
    china = delta(262, 296)
    assert china["diplomacy"]["players"]["1"]["they_have_embassy"] == [True, False]
    assert china["envoys"]["new_city_state_ids"] == [6, 9]
    assert "AT WAR" not in result(hv[271]) and "ordinary trade unavailable" in result(hv[290])
    assert result(hv[268]) == result(hv[293])
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(hv[315])
    for log in (hu, hv):
        close = json.loads(log[max(log)])
        assert close["event"] == "session_closing" and not close["unresolved"]
    print("Verified both war branches, city-state tie and peace, spy outcome, recovery and restore")


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
