"""Verify Egypt T231 using the actual local logs. Run this module directly."""
import json
from pathlib import Path

from test_power_timeline import city, frame
from test_trade_timeline import ledger, result


def data(raw):
    return json.loads(result(raw))


def disposition(raw):
    return json.loads(raw)["disposition"]


def check_preferences(x, y):
    assert frame(x, 6) == frame(x, 109) == frame(y, 6) == frame(y, 124)
    for old, new in ((25, 16), (42, 30)):
        assert result(x[old]) == result(y[new]) and result(y[new]).startswith("NO_CHANGE")
        assert disposition(x[old])["submitted"] is None and disposition(y[new])["submitted"] is False
    for old, new in ((29, 20), (46, 34)):
        assert disposition(x[old])["next_command"] == "pending"
        assert disposition(y[new])["next_command"] == "city list" and disposition(y[new])["submitted"] is False
    assert "CITY_ID_CHANGED" in result(y[34]) and "131073" in result(y[37])
    for index, (kind, surplus) in enumerate(zip(
        ("PRODUCTION", "FOOD", "GOLD", "SCIENCE", "CULTURE", "FAITH", "DEFAULT"), (5, 6, 0, 4, 5, 5, 5), strict=True
    )):
        actual = data(y[42 + index * 7])
        assert actual == data(x[51 + index * 7])
        assert actual["city"]["food_surplus"] == surplus and actual["city"]["population"] == 10
        prefs = actual["city"]["yield_preferences"]
        assert [k for k, v in prefs.items() if v["favored"]] == ([] if kind == "DEFAULT" else ["YIELD_" + kind])
        assert all(v["ignored"] is False for v in prefs.values())
        assert sum(p["citizens"] for p in actual["plots"]) == 11
        assert len(actual["plots"]) == 18
    assert result(x[13]) == result(x[124]) == result(y[9]) == result(y[101])
    for a, b in ((113, 90), (117, 94), (121, 98)):
        assert "SPY_ALREADY_ASSIGNED_OR_UNKNOWN" in result(x[a]) and "SPY_ALREADY_ASSIGNED_OR_UNKNOWN" in result(y[b])
        assert disposition(x[a])["next_command"] == "help spy action"
        assert disposition(y[b])["next_command"] == "spy list" and disposition(y[b])["submitted"] is False


def check_yields(x, y, z, a):
    assert frame(x, 6) == frame(a, 6)
    for old, new in ((6, 9), (9, 12), (12, 15)):
        assert data(z[old]) == data(a[new])
    for old, new in ((106, 21), (109, 24), (112, 27), (115, 30)):
        assert disposition(y[old])["next_command"] == "pending"
        assert disposition(a[new])["next_command"] == "city list"
        assert data(a[new])["status"] == "unknown" and data(a[new])["error"]
    for key in ("native_fields_complete", "native_conditions_complete"):
        assert data(y[115])[key] is True and data(a[30])[key] is False
    assert "131073" in result(a[39])
    for w, single in ((42, 45), (36, 15), (48, 51), (54, 57)):
        worker = data(a[w])["city"]
        one, = data(a[single])["cities"]
        assert one == next(c for c in data(a[9])["cities"] if c["city_id"] == worker["city_id"])
        growth = next(c for c in data(a[12])["cities"] if c["city_id"] == worker["city_id"])
        assert all(worker[k] == one[k] == growth[k] for k in ("population", "food_surplus", "owner"))
        assert len(one["policy_conditions"]) == 2
    assert data(a[64])["city"]["food_surplus"] == data(a[67])["cities"][0]["food_surplus"] == 0
    assert data(a[70])["cities"][0]["food_surplus"] == 0
    for n, turns, food, growth in [(88, 14, 0, -1), (95, 13, 5, 2), (102, 13, 6, 1), (109, 13, 5, 2)]:
        info = frame(a, n)
        target = city(info, 131073)
        quote, = [p for p in info["production_131073"] if p["item_name"] == target["currently_building"]]
        assert quote["turns"] == target["production_turns_left"] == turns and quote["cost"] == 140
        assert (target["food_surplus"], target["turns_to_grow"]) == (food, growth)


def check_placement(a, b, c, d):
    assert "11,10" in result(a[114]) and "DISTRICT_THEATER" in result(a[124])
    assert "11,10" in result(a[150]) and "11,10" not in result(a[168])
    assert disposition(a[157])["next_command"] == "city production 131073"
    assert disposition(a[172])["next_command"] == disposition(b[10])["next_command"] == "help city set-production"
    assert frame(a, 165) == frame(d, 6) == frame(d, 25)
    assert frame(b, 6) == frame(c, 6) == frame(d, 62)
    assert "productionHead" in result(c[13]) and disposition(c[13])["status"] == "error"
    for n, read in ((10, 13), (17, 20)):
        assert disposition(d[n])["next_command"] == "city district 131073 DISTRICT_THEATER"
        assert "--x 11 --y 10" in result(d[read])
    assert result(d[29]).startswith("PRODUCING|DISTRICT_THEATER") and "underway at (11,10)" in result(d[32])
    assert frame(a, 129) == frame(d, 40)
    assert "without coordinates" in result(d[35]) and "BUILDING_EIFFEL_TOWER" in result(d[44])
    assert disposition(d[51])["next_command"] == "city wonder 131073 BUILDING_EIFFEL_TOWER"
    assert "already in production" in result(d[47]) == result(d[54])
    assert "--x 11 --y 10" in result(d[57])


def capture():
    x, y, z, a, b, c, d = [ledger(Path(".scratch/civ6"), tag) for tag in ("GX", "GY", "GZ", "HA", "HB", "HC", "HD")]
    check_preferences(x, y)
    check_yields(x, y, z, a)
    check_placement(a, b, c, d)
    e = ledger(Path(".scratch/civ6"), "HE")
    assert frame(e, 6) == frame(x, 6) == frame(e, 96)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(e[91])
    assert "No pending diplomacy" in result(e[99]) and not json.loads(e[101])["runtime"]["has_pending"]
    for old, new in ((10, 39), (17, 46), (51, 75)):
        assert result(d[old]) == result(e[new])
        assert disposition(d[old])["next_command"] == disposition(e[new])["next_command"]
    assert frame(a, 165) == frame(e, 54) and frame(e, 83) == frame(b, 6)
    assert result(e[28]) == result(e[61]) == result(d[32])
    assert result(e[35]) == result(e[42]) == result(e[49]) == result(d[13])
    assert result(e[71]) == result(e[78]) == result(d[54])
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(d[70])
    assert len(frame(d, 75)) == 18 and frame(d, 75) == frame(x, 6)
    assert "No pending diplomacy" in result(d[78]) and not json.loads(d[80])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified Egypt T231 workforce, policy, spy, production and restored city reports.")
