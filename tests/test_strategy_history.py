import csv
import json

import pytest

from scripts.civ_strategy.history import load_history, turn_frame

PANEL = """=== VICTORY PROGRESS ===
  甲: 1/50 VP | 24 techs | 2 spaceports | native progress/turn 1
  启动系外行星探索: building | 28% | 11 turns | 罗马 | prerequisite TECH_SMART_MATERIALS (researched=True) | cost 2100
  甲: score 71 | 2 cities | science 40 | culture 30 | gold +10 | military 100
"""
RACE = "  甲: space race observed | 2 completed spaceport(s) | 40/50 VP | near requirement (>=75%) | completed milestones 4"
QUOTES = """Units:
  UNIT_BUILDER (production unavailable, invested 0, current cost 80; gold 320)
  UNIT_SPEARMAN (production 33, 2 turns, invested 0; gold 260 [cannot buy])
  DISTRICT_CAMPUS [REPAIR] at (45,22) (production 55, 3 turns, invested 0)
"""


def call(seq, tool, result="", status=None, **data):
    return dict(turn=20, seq=seq, tool=tool, result=result, params={"city_id": 7},
                outcome=dict(status=status, data=data))


def test_first_order_cutoff_does_not_consume_later_forecasts():
    rows = [
        call(1, "get_city_production", QUOTES),
        call(2, "set_city_production"),
        call(3, "get_cities", "1 cities:\n  罗马 (pop 4) at (3,4) — Food 4 Prod 12 Gold 8 | Building: UNIT_SPEARMAN (2 turns) | HP:200/200 [id:7]"),
        call(4, "get_victory_progress", PANEL),
        call(5, "get_victory_progress", PANEL.replace("1/50", "2/50")),
    ]
    frame = turn_frame(20, "乙", rows)
    assert frame["cities"] == [] and frame["victory"] is None
    assert frame["source"] == {"production_7": 1}
    assert [(p["name"], p["turns"], p["is_repair"]) for p in frame["production"][7]] == [
        ("UNIT_SPEARMAN", 2, False), ("DISTRICT_CAMPUS", 3, True)]
    assert frame["intel_source"] == 4 and frame["intel"][0]["science_vp"] == 1
    alt = turn_frame(20, "乙", rows[2:])
    assert alt["cities"][0]["production_turns_left"] == 2
    assert alt["victory"]["space_projects"][0]["progress_pct"] == 28
    assert alt["victory"]["players"][0]["military_strength"] == 100


@pytest.mark.parametrize("status", ["pending", "unknown"])
def test_handoff_blocked_before_observed_turn_changes(status):
    frame = turn_frame(20, "乙", [
        call(1, "end_turn", RACE, "confirmed", to_turn=20),
        call(2, "end_turn", "", status),
        call(3, "get_turn_status", "observed_turn=20", "observed"),
        call(4, "get_victory_progress", PANEL),
        call(5, "get_city_production", QUOTES),
    ])
    assert frame["source"] == {} and frame["intel_source"] == 1
    assert frame["intel"][0]["milestones"] == 4 and frame["intel"][0]["science_rate"] is None


def test_indexed_episode_isolates_turns_and_terminal_labels(tmp_path):
    root = tmp_path / "核对/01-A"
    root.mkdir(parents=True)
    (tmp_path / "评测").mkdir()
    save = "ai_challenge_01_test"
    end = dict(terminal=True, is_defeat=True, victory_type="VICTORY_TECHNOLOGY")
    rows = [
        call(1, "load_game_save", f"Loaded {save}: ok", "confirmed", checkpoint_verified=True, turn=20, save_name=save),
        call(2, "get_game_overview", "Turn 20/500 | 乙 (君主) | Score: 10", "observed", turn=20),
        call(3, "get_city_production", QUOTES),
        call(4, "get_diplomacy", "1 civilizations:\n  甲 (国王) — WAR (-12) **AT WAR** [player 1]"),
        call(5, "end_turn", RACE, "confirmed", from_turn=20, to_turn=21),
        call(6, "end_turn", "GAME OVER — DEFEAT. King of 甲 won a Technology victory.", "confirmed", **end),
    ]
    for title, i in [("开局回执", 0), ("终局回执", -1), ("终局状态", -1)]:
        if title == "终局状态":
            rows[i]["outcome"]["data"]["observed_turn"] = 21
        (root / f"{title}.json").write_text(json.dumps({"structuredContent": rows[i]}))
    with (tmp_path / "评测/工具索引.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["关卡", "局内序号", "回合", "工具", "时间 UTC", "原文件与行", "交接观测回合"])
        for i, row in enumerate(rows, 1):
            row["timestamp"] = f"2026-01-01T00:00:0{i}+00:00"
            writer.writerow(["01", i, 20 if i < 5 else 21, row["tool"], row["timestamp"], f"a.jsonl:{i}", ""])
    log = tmp_path / "a.jsonl"
    log.write_text("\n".join(map(json.dumps, rows)))
    frames, labels = load_history(tmp_path, tmp_path)
    first, second = frames["01"]
    assert first["wars"] == ["甲"] and first["ours"] == second["ours"] == "乙"
    assert second["wars"] is None and not second["production"] and second["intel_source"] == 5
    assert labels["01"]["winner"] == "甲" and "winner" not in second
    rows[4]["outcome"]["data"]["to_turn"] = 22
    log.write_text("\n".join(map(json.dumps, rows)))
    with pytest.raises(ValueError, match="推进记录有断点"):
        load_history(tmp_path, tmp_path)
