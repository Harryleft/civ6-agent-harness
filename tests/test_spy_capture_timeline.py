"""Compare two real Egypt T225–231 branches. Run directly with local game ledgers."""
import json
from pathlib import Path

from test_power_timeline import frame
from test_trade_timeline import ledger, result


def disposition(raw):
    return json.loads(raw)["disposition"]


def same_except_notifications(a, b):
    assert len(a) == len(b) == 18
    assert {k for k in a if a[k] != b[k]} <= {"notifications"}


def check_orders(f, g, i):
    assert frame(f, 28) == frame(g, 9) and frame(f, 82) == frame(g, 63)
    same_except_notifications(frame(g, 9), frame(i, 9))
    same_except_notifications(frame(g, 63), frame(i, 41))
    for old, fixed, final in ((40, 21, 13), (44, 25, 17), (60, 41, 21)):
        assert result(f[old]) == result(g[fixed]) == result(i[final])
        assert disposition(f[old])["next_command"] == ("help spy action" if old == 60 else "pending")
        for raw in (g[fixed], i[final]):
            d = disposition(raw)
            assert d["status"] == "not_submitted" and d["submitted"] is False and d["next_command"] == "spy list"
    assert result(f[25]) == result(f[63]) == result(g[6]) == result(g[44]) == result(i[6]) == result(i[24])
    for a, b, c in ((67, 48, 28), (70, 51, 31), (74, 55, 35), (77, 58, 38)):
        assert result(f[a]) == result(g[b]) == result(i[c])
    assert "COUNTERSPY|target:15,14|city:0,196610|end_turn:233" in result(i[28])
    assert "TRAVEL|target:23,29|city:1,196610|end_turn:227" in result(i[35])
    assert "in transit to 邯郸" in result(i[38]) and "1703947" not in result(i[38])
    assert "in transit to 邯郸" in result(i[68])
    assert "Turn 225 -> 226" in result(i[65])
    assert "effective_envoys:16->17" in result(i[50]) and "effective_envoys:17->18" in result(i[74])


def check_reminders(g, h):
    assert result(g[226]) == result(h[6])
    for line in ("target=1900555 kind=1", "target=65536 kind=2 size=0 hash=0", "target=131073 kind=2 size=1 hash=0"):
        assert line in result(h[6])
    assert result(g[182]) == result(h[12]) and "execute command now: no" in result(h[12])
    assert result(g[221]) == result(h[18]) and "invested 56" in result(h[18]) and "敌人占领" in result(h[18])
    assert result(g[218]).count("生产已完成") == 2 and "哈马迪可升级。  -> unit list" in result(g[218])
    assert result(h[9]).count("生产已完成") == 1 and "city production 131073" in result(h[9])
    assert "promotion unavailable now" in result(h[9]) and "哈马迪可升级。  ->" not in result(h[9])
    before, after = frame(g, 202), frame(h, 21)
    same_except_notifications(before, after)
    notices = after["notifications"]
    promotion, = [n for n in notices if n["type_name"] == "NOTIFICATION_UNIT_PROMOTION_AVAILABLE"]
    assert promotion["promotion_available"] is False and promotion["resolution_hint"] is None
    interrupted, = [n for n in notices if n["production_head_unknown"]]
    assert (interrupted["x"], interrupted["y"]) == (10, 8) and interrupted["is_action_required"]
    assert "选择生产项目" not in result(h[39]) and "promotion unavailable now" in result(h[48])


def check_arrival(g, h, i):
    assert result(g[135]) == result(i[92]) and "id:1900555 [Recruit] 哈马迪" in result(i[92])
    assert "SPY_ID_CHANGED" in result(i[99]) and "MISSION_REQUIRES_NATIVE_TARGET_PLOT|20,29" in result(i[103])
    assert result(g[150]) == result(i[107]) and "DISRUPT_ROCKETRY|target:20,29|city:1,196610|end_turn:231" in result(i[107])
    same_except_notifications(frame(g, 138), frame(i, 95))
    same_except_notifications(frame(g, 158), frame(i, 113))
    assert frame(h, 21) == frame(i, 131)
    assert result(g[176]).count("生产已完成") == 2 and result(i[122]).count("生产已完成") == 1
    assert "promotion unavailable now" in result(i[122]) and "city production 131073" in result(i[122])
    for orig, replay in ((6, 140), (9, 134), (12, 128), (18, 137), (27, 143), (36, 152)):
        assert result(h[orig]) == result(i[replay])
    assert "routes:1/2" in result(i[143]) and "亚历山大 -> 底比斯" in result(i[152])
    assert "mission: DISRUPT_ROCKETRY" in result(i[167])



def check_capture(h, i):
    assert "mission: DISRUPT_ROCKETRY" in result(i[179])
    assert disposition(i[191])["status"] == "pending" and result(h[94]) == result(i[194])
    assert "30点" in result(i[194]) and "POSITIVE" in result(i[194])
    assert "SESSION_CONTINUES" in result(i[207]) and "EXIT" in result(i[210])
    assert "SESSION_CLOSED" in result(i[214]) and "No pending diplomacy" in result(i[217])
    assert "cause unknown" in result(h[126]) and "间谍被俘" in result(h[126])
    assert result(h[137]) == result(i[231]) and "NOTIFICATION_SPY_CAPTURED valid=false" in result(i[231])
    event, = [line for line in result(i[220]).splitlines() if "id:1900555" in line]
    assert "NOTIFICATION_SPY_CAPTURED (unit ID unverified)" in event and "在邯郸执行破坏火箭研究任务时被捕" in event
    assert "cause unknown" not in event and "Last seen at (20,29)" in event
    assert frame(h, 140) == frame(i, 234)
    for before, after in ((h[104], h[134]), (i[200], i[228])):
        assert disposition(before)["status"] == "unknown" and "Favor: 81 " in result(before)
        assert disposition(after)["status"] == "observed" and "Favor: 111 " in result(after)
    assert result(h[131]) == result(i[225]) == result(i[253])
    assert "held by player 1: 哈马迪 (owner 0, name index 24" in result(i[225])
    assert "They can return: 哈马迪 (name index 24)" in result(i[240])
    assert "SPY_ID_CHANGED" in result(i[247]) and disposition(i[247])["submitted"] is False
    assert "UNIT_ID_CHANGED" in result(i[250]) and "no longer present" in result(i[237])


def capture():
    f, g, h, i = [ledger(Path(".scratch/civ6"), tag) for tag in ("HF", "HG", "HH", "HI")]
    check_orders(f, g, i)
    check_reminders(g, h)
    check_arrival(g, h, i)
    check_capture(h, i)
    assert "Loaded AdvancedModesEgyptT231SlotsGF" in result(i[263])
    original, restored = frame(f, 6), frame(i, 271)
    assert len(original) == len(restored) == 18 and result(f[9]) == result(i[268])
    for row in restored["notifications"]:
        row.pop("promotion_available")
        row.pop("production_head_unknown")
    assert original == restored
    assert "No pending diplomacy" in result(i[274]) and not json.loads(i[276])["runtime"]["has_pending"]


if __name__ == "__main__":
    capture()
    print("Verified Egypt T225–231 assignments, interrupted production, diplomacy, captivity and restoration.")
