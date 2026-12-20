"""Compare independent native sessions. Replay observations only within each session."""
import json
from pathlib import Path

from civ_api import planning
from test_strategic_plan_timeline import decision
from test_trade_timeline import ledger, result


def check(root):
    old, fixed = (ledger(root, key) for key in ("IU", "IV"))

    def commands(log):
        return {n: e["input"] for n, raw in log.items() if (e := json.loads(raw))["event"] == "command"}

    assert commands(old) == commands(fixed) and len(commands(old)) == 83
    for n in (6, 27, 30, 49, 58, 72, 75, 83, 95, 118, 126, 134, 157, 169, 175, 189, 195, 225):
        assert decision(old, n) == decision(fixed, n), n

    for key, log in (("IU", old), ("IV", fixed)):
        path = root / f"AdvancedSeven-20261212-{key}" / "debug.jsonl"

        def compare(a, b):
            return planning.read_pair(path, a, b)[1]

        assert decision(log, 6) == decision(log, 225)
        assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(log[211])
        assert "No pending trade deals" in result(log[231])
        assert not any(json.loads(log[233])["runtime"]["pending"].values())
        assert json.loads(log[235])["unresolved"] is False
        assert result(log[33]).startswith("ACCEPTED|") and "cleanup confirmed" in result(log[44])
        trade = compare(30, 49)["overview"]
        assert trade["gold"] == [238.50390625, 225.50390625] and "gold_per_turn" not in trade
        assert trade["gold_installments"] == [[], [dict(partner_id=3, amount=4, direction="pay",
                                                     enacted_turn=231, remaining_turns=30, duration=30)]]
        assert "Pay player 3: 4 gold/turn" in result(log[52])
        assert "POLICY_FORCE_MODERNIZATION" in result(log[66])
        assert compare(49, 72)["units"]["changed"]["1638404"]["upgrade_cost"] == [205, 100]
        for n in (27, 58, 75, 95):
            plan = json.loads(log[n])["plan"]
            assert plan["submitted"] is False
            if n == 95:
                assert plan["status"] == "no_candidates" and plan["first_decisions"] == []
            else:
                assert plan["lower"] == plan["upper"] == 10
                assert plan["first_decisions"] == [dict(group="unit:1638404", history=[], choice="upgrade:UNIT_SUBMARINE")]
        assert "UPGRADED|unit:2228226|type:56->72,old_unit:1638404" in result(log[78])
        assert "resource_quote:1,resource_net_change:0" in result(log[78])
        assert "OIL: 25/25 (+6/turn)" in result(log[89])
        assert "UNIT_ID_CHANGED" in result(log[101]) and json.loads(log[101])["disposition"]["submitted"] is False
        upgrade = compare(72, 83)
        assert upgrade["units"] == {"added": {"2228226": "UNIT_SUBMARINE"}, "removed": {"1638404": "UNIT_PRIVATEER"}}
        assert upgrade["overview"]["gold"] == [150.50390625, 50.50390625]
        assert upgrade["overview"]["unit_maintenance"] == [31, 33]
        assert upgrade["overview"]["era_score"] == [18, 19]
        assert decision(log, 72)["overview"]["score"] == decision(log, 83)["overview"]["score"] == 363
        skipped = compare(118, 126)["units"]["changed"]
        assert len(skipped) == 9 and all(u["ready_to_move"] == [True, False] for u in skipped.values())
        assert "Turn 231 -> 232" in result(log[129])
        tick = compare(126, 134)
        assert tick["overview"]["gold"] == [50.50390625, 49.375]
        assert tick["overview"]["era_score"] == [19, 20]
        assert tick["overview"]["gold_installments"][1][0]["remaining_turns"] == 29
        assert tick["envoys"]["city_states"]["4"]["known_rival_envoys"]["1"] == [19, 16]
        assert "OIL: 25/25 (+5/turn)" in result(log[146]) and "demand 1" in result(log[146])
        assert tick["units"]["changed"]["2228226"]["moves_remaining"] == [0, 4]
        assert "RANGE_ATTACK" in result(log[152])
        assert compare(134, 157)["units"]["changed"]["2228226"]["moves_remaining"] == [4, 0]
        assert tick["research"]["current_civic_progress_pct"] == [28, 32]
        assert compare(157, 169)["research"]["current_research_turns"] == [2, 12]
        assert compare(169, 175)["research"]["current_civic_turns"] == [18, 29]
        assert result(log[186]).startswith("PROMOTED|") and result(log[192]).startswith("ESCAPE_ROUTE_CONFIRMED|")
        assert compare(189, 195)["units"] == {"removed": {"1769472": "UNIT_SPY"}}


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
