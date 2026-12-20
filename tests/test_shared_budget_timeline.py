"""Audit the actual paired T231 native orders, plus the T232 queue interruption."""
import json
from pathlib import Path

from civ_api import planning
from test_power_timeline import frame
from test_trade_timeline import ledger, result


def plan(log, n, replay=True):
    event = json.loads(log[n])
    advice = event["plan"]
    assert advice["status"] == "optimal" and advice["upper"] == advice["lower"]
    if replay:
        fresh = planning.optimize(json.loads(result(log[n])), preferences=advice["preferences"])
        assert fresh["first_decisions"] == advice["first_decisions"]
    return [r["choice"] for r in advice["first_decisions"]]


def purchase(snapshot, cid, name, currency):
    row, = [k for k in snapshot[f"production_{cid}"] if k["item_name"] == name]
    return next(q for q in row["purchases"] if q["currency"] == "YIELD_" + currency)


def refusal(raw):
    row = json.loads(raw)
    assert row["disposition"]["submitted"] is False
    return row["result"]["structuredContent"]["outcome"]["data"]["reason"]


def check(root):
    hn, ho, hp = (ledger(root, session) for session in ("HN","HO","HP"))
    base = frame(hn, 6)
    assert base == frame(ho, 33) == frame(ho, 98)
    assert len(base) == 18 and base["overview"]["turn"] == 231
    assert "PRODUCING|UNIT_TRADER|5 turns" in result(hn[23])
    assert "PURCHASED|UNIT_TRADER" in result(hn[54]) and "cost:210" in result(hn[54])
    assert "Building: UNIT_TRADER (5 turns)" in result(hn[68])
    assert "traders=2/2" in result(hn[113])
    assert "131073 size=1 trader=true turns=5 progress=0 canProduce=false canStart=false" in result(hn[113])
    assert "Turn 231 -> 232" in result(hn[130]) and "completion unconfirmed" in result(hn[130])
    assert "131073 size=1 trader=false turns=-1 progress=0" in result(hn[135])
    assert len(frame(hn, 141)["trade"]["traders"]) == 2
    assert "keep:UNIT_TRADER" in plan(ho, 104)
    assert "keep:UNIT_TRADER" in plan(ho, 121, False)
    assert "keep:UNIT_TRADER" not in plan(hp, 12)
    assert "check trade capacity" in result(hp[9])
    assert "UNIT_CULTIST model=COST_PROGRESSION_PREVIOUS_COPIES" in result(ho[36])
    assert "UNIT_BUILDER model=COST_PROGRESSION_PREVIOUS_COPIES" in result(ho[36])
    after_two = frame(ho, 74)["overview"]
    for key, currency, first, second, old, cid, cost, reserve in (
        ("UNIT_CULTIST","FAITH",48,68,39,131073,120,2060),
        ("UNIT_BUILDER","GOLD",57,71,42,196610,115,18),
    ):
        action = f"buy:{currency.lower()}:UNIT:{key}"
        assert plan(ho, old, False).count(action) == 2
        assert purchase(base, cid, key, currency)["cost"] == 110
        assert purchase(frame(ho, 65), cid, key, currency)["cost"] == cost
        assert "cost:110|" in result(ho[first]) and f"cost:{cost}|" in result(ho[second])
        assert after_two[currency.lower()] == base["overview"][currency.lower()] - 110 - cost < reserve
        now, later, relaxed, debit = (31,43,60,77) if currency=="FAITH" else (34,52,63,80)
        assert json.loads(ho[old])["plan"]["preferences"] == json.loads(hp[now])["plan"]["preferences"]
        assert plan(hp, now).count(action) == 1 and plan(hp, later).count(action) == 0
        assert plan(hp, relaxed).count(action) == 1
        assert f"cost:{cost}|" in result(hp[debit])
        assert frame(hp, 57)["overview"][currency.lower()] >= reserve
        new_reserve = json.loads(hp[relaxed])["plan"]["preferences"]["reserve"][currency.lower()]
        assert new_reserve <= frame(hp, 83)["overview"][currency.lower()] < reserve
    for prior, current, reason in ((135,66,"CURRENCY_NOT_SUPPORTED"),(141,69,"CANNOT_PURCHASE")):
        assert refusal(ho[prior]) == "CANNOT_PURCHASE" and "stack traceback" in result(ho[prior])
        assert refusal(hp[current]) == reason and "stack traceback" not in result(hp[current])
    assert "相同类型" in result(hp[69])
    assert refusal(hp[72]) == "INSUFFICIENT_BALANCE"
    for n, old in ((28,33),(57,65),(83,74)):
        data = frame(hp,n)
        for k, records in data.items():
            if k.startswith("production_"):
                for r in records:
                    model = r.pop("purchase_cost_model")
                    if r["item_name"] in ("UNIT_CULTIST","UNIT_BUILDER"):
                        assert model == "COST_PROGRESSION_PREVIOUS_COPIES"
        assert data == frame(ho, old)
    assert frame(hp, 101) == frame(hp,28)
    assert "keep:UNIT_TRADER" in plan(hp,107)
    assert "keep:UNIT_TRADER" not in plan(hp,124)
    assert result(ho[118]) == result(hp[121]) == result(hn[113])
    assert result(ho[110]) == result(hp[113])
    assert "Building: UNIT_TRADER (5 turns)" in result(ho[115]) and "check trade capacity" in result(hp[118])
    assert json.loads(ho[124])["disposition"]["next_command"] == "help city set-production"
    assert json.loads(hp[127])["disposition"]["next_command"] == json.loads(hp[128])["input"]
    assert "TRADER_CAPACITY_REACHED (2/2)" in result(hp[130])
    assert refusal(ho[130]) == "CANNOT_PURCHASE" and refusal(hp[133]) == "INSUFFICIENT_BALANCE"
    assert "stack traceback" not in result(hp[133]) and "stack traceback" not in result(hp[110])
    assert "PRODUCING|UNIT_BUILDER|2 turns" in result(hp[138])
    assert "Turn 231 -> 232" in result(hp[155])
    after = frame(hp,163)
    assert after["overview"]["turn"] == 232
    builder, = [i for i in after["production_131073"] if i["item_name"] == "UNIT_BUILDER"]
    assert builder["production_progress"] == 26 and builder["turns"] == 1
    assert all(k != "ENDTURN_BLOCKING_PRODUCTION" for k,_ in after["blockers"])
    assert any(k == "ENDTURN_BLOCKING_PRODUCTION" for k,_ in frame(hn,141)["blockers"])
    hq = ledger(root, "HQ")
    assert frame(hp, 181) == frame(hp, 28)
    assert "gold 135 [can buy" in result(hp[184])
    assert "building:7|cost:135|balance:238.50390625->103.50390625" in result(hp[187])
    assert "BUILDING_ALREADY_PRESENT" in result(hp[192]) == result(hq[14])
    assert refusal(hp[195]) == "BUILDING_ALREADY_PRESENT_OR_UNKNOWN"
    assert refusal(hq[9]) == "BUILDING_ALREADY_PRESENT"
    assert frame(hp,200) == frame(hq,6) == frame(hq,17)
    assert frame(hq,33) == frame(hp,28) and frame(hq,44) == frame(hp,200)
    assert result(hq[36]) == result(hp[187]) and refusal(hq[41]) == "BUILDING_ALREADY_PRESENT"
    assert frame(hq,62) == frame(hp,28) and result(hq[65]) == result(hp[184])
    assert not any(json.loads(hq[67])["runtime"]["pending"].values())


if __name__ == "__main__":
    check(Path(".scratch/civ6"))
    print("Verified shared reserves, repricing, trader queues, T232 production, building purchase and T231 restore.")
