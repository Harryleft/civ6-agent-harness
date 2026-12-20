"""Check Egypt's T231 policy, alternative coast purchases, and T232 harbor."""
import json
from pathlib import Path

from test_trade_timeline import ledger, result


def verify(root):
    old, new = (ledger(root, suffix) for suffix in ("IA", "IB"))

    def decision(log, n):
        data = json.loads(result(log[n]))
        assert data["status"] == "ready" and not any(data["pending"].values())
        assert len(data["sections"]) == 18
        return {key: section["data"] for key, section in data["sections"].items()}

    def pending(log, n):
        return {k for k, v in json.loads(log[n])["runtime"]["pending"].items() if v}

    start = decision(old, 6)
    assert start == decision(old, 162) == decision(new, 6) == decision(new, 162) == decision(new, 396)
    for log in old, new:
        assert not json.loads(log[max(log)])["unresolved"]
        assert json.loads(log[64])["input"] == "policy set 1=POLICY_EXPROPRIATION"
        for n in 41, 44:
            assert "(16,11): gold 145; balance 238.50390625; can buy yes" in result(log[n])
        for n in 90, 93:
            assert "(16,11): gold 116; balance 163.50390625; can buy yes" in result(log[n])
        assert not pending(log, 98)

    assert "paid:true|policy_entered:false" in result(old[66]) and "POLICY_READY" in result(old[66])
    assert pending(old, 68) == {"action"} and not pending(old, 87)
    assert json.loads(old[77])["disposition"]["next_command"] == "unit list"
    assert "Slot 1 (Economic): 公共工程" in result(old[82])
    assert result(old[85]) == result(new[66]) == result(new[165])
    assert result(new[66]).startswith("POLICIES_SET|")
    assert not pending(new, 68) and not pending(new, 167)
    for n in 71, 74:
        assert "(16,11): gold 145; balance 163.50390625" in result(old[n])
        assert "(16,11): gold 116; balance 163.50390625" in result(new[n])
    assert "Slot 1 (Economic): 征收" in result(new[82])
    for n, before, after, command in [
        (47, "PLOT_NOT_PURCHASABLE", "PLOT_NOT_PURCHASABLE", "city tiles 131073"),
        (52, "CITY_ID_CHANGED", "CITY_ID_CHANGED", "city list"),
        (122, "PLOT_UNAVAILABLE_OR_OWNED", "PLOT_ALREADY_OWNED", "city tiles 196610"),
        (127, "INSUFFICIENT_GOLD_OR_COST_UNAVAILABLE", "INSUFFICIENT_GOLD", "city tiles 65536"),
    ]:
        assert json.loads(old[n-2])["input"] == json.loads(new[n-2])["input"]
        assert f"TILE_PURCHASE_REFUSED|{before}\nstack traceback" in result(old[n])
        assert json.loads(old[n])["disposition"]["next_command"] == "help city buy-tile"
        row = json.loads(new[n])
        assert row["disposition"]["status"] == "not_submitted"
        assert row["disposition"]["next_command"] == command
        assert row["result"]["structuredContent"]["outcome"]["data"]["reason"] == after
        assert "stack traceback" not in result(new[n])
    assert "short 68.49609375" in result(new[104])
    assert result(old[96]) == result(new[96])
    for n, city in [(96, 65536), (176, 196610)]:
        assert result(new[n]) == f"TILE_PURCHASED|(16,11)|city:{city}|cost:116|gold:163.50390625->47.50390625"
    for n in 104, 107, 181, 184:
        assert "(16,11)" not in result(new[n])
    for n in 110, 113, 187, 190:
        report = json.loads(result(new[n]))["report"]
        assert ("(16,11) [plot:676]" in report) == (n in (110, 190))

    alex, thebes = decision(new, 116), decision(new, 193)
    assert alex == decision(old, 116)
    key = "production_196610"
    assert [k for k in alex if alex[k] != thebes[k]] == [key]
    harbor, = [p for p in alex[key] if p["item_name"] == "DISTRICT_HARBOR"]
    assert harbor["can_produce"] is False and harbor["turns"] is None
    harbor.update(can_produce=True, turns=1)
    assert alex == thebes
    assert "1 native available tiles" in result(new[203]) and "(16,11)" in result(new[203])
    assert "(16,11)" not in result(new[206])
    for n, target in [(219, "16,11"), (257, "16,10")]:
        assert f"CANNOT_START|DISTRICT_HARBOR|target:{target}" in result(new[n])
    assert result(new[224]) == result(new[268]) == "PRODUCING|DISTRICT_HARBOR|1 turns"
    assert "HARBOR(16,11) [completion unconfirmed]" in result(new[232])
    assert "PRODUCING|PROJECT_ENHANCE_DISTRICT_INDUSTRIAL_ZONE" in result(new[246])
    assert "existing unfinished site (16,11)" in result(new[251]) == result(new[262])
    assert "底比斯 finished building DISTRICT_HARBOR" in result(new[354])
    assert "HARBOR(16,11) [complete]" in result(new[365])
    assert "(16,11): COAST [HARBOR]" in result(new[371])
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(new[382])
    assert not pending(new, 398)
    print("Egypt T231 restored. Policy confirmed, two alternate purchases, T232 harbor completed.")


if __name__ == "__main__":
    verify(Path(".scratch/civ6"))
