import json

import pytest

from scripts.civ_strategy.journal import add, entries
from scripts.civ_strategy.record import record, verify
from test_planning import laser_frame


NOTE = dict(kind="decide", level="A", choice="提前增援", reason="敌军逼近",
            expected="两回合内增援到位", reconsider="敌军改道", alternatives=["维持科研"],
            city=65536, item="UNIT_SPEARMAN", due=191)


def frames():
    return [dict(sequence=seq, scope=["run", 2, "S3", "秦", 7, 0], state=dict(turn=turn))
            for seq, turn in [(4, 189), (7, 189), (11, 190), (15, 191), (19, 192)]]


def test_verified_advice_is_never_a_declaration(tmp_path):
    transcript, ledger, journal = [tmp_path / name for name in ("debug", "advice", "journal")]
    event = dict(event="tool_result", tool="get_decision_context", run_id="r", sequence=1,
                 disposition=dict(status="ready"), is_error=False,
                 result=dict(content=[dict(type="text", text=json.dumps(laser_frame(30)))]))
    transcript.write_text(json.dumps(event))
    record(transcript, ledger, "S0", {}, decision="legacy")
    rows = list(verify(transcript, ledger))
    assert entries(journal, rows) == [] and not journal.exists()
    note = dict(NOTE, due=rows[-1]["state"]["turn"] + 2)
    first = add(journal, rows, note)
    prefix = journal.read_bytes()
    other = add(journal, rows, dict(note, city=65537))
    assert first["id"] != other["id"] and first["scope"] == rows[0]["scope"]
    assert journal.read_bytes().startswith(prefix)
    assert entries(journal, rows, 1) == [first, other]
    assert entries(journal, rows, 0) == []
    with pytest.raises(ValueError, match="Duplicate"):
        add(journal, rows, dict(note, reason="不同措辞", choice=" 提前增援 "))
    assert list(verify(transcript, ledger)) == rows


def test_review_chain_is_as_of_the_inclusive_frame(tmp_path):
    path, rows = tmp_path / "notes", frames()
    initial = add(path, rows[:1], NOTE)
    review = dict(kind="review", parent=initial["id"], reason="敌军已改道", verdict="revise",
                  choice="恢复科研", item="PROJECT_ENHANCE_DISTRICT_CAMPUS", due=190)
    with pytest.raises(ValueError):
        add(path, rows[:1], review)
    changed = add(path, rows[:2], review)
    keep = dict(kind="review", parent=initial["id"], reason="未再接敌", verdict="keep")
    held = add(path, rows[:3], keep)
    assert held["choice"] == changed["choice"] and held["due"] == 190
    assert held["city"] == initial["city"] and initial["choice"] == NOTE["choice"]
    assert entries(path, rows[:1], 6) == [initial]
    assert entries(path, rows, 7) == [initial, changed]
    assert entries(path, rows[:3], 11) == [initial, changed, held]
    for invalid in (dict(keep, parent=held["id"]), dict(keep, verdict="revise"), dict(keep, verdict="win")):
        with pytest.raises(ValueError):
            add(path, rows[:4], invalid)
    add(path, rows[:4], dict(keep, verdict="close"))
    with pytest.raises(ValueError, match="closed"):
        add(path, rows, keep)
    assert len(entries(path, rows)) == 4


def test_journal_checks_scope_chain_advice_and_last_entry(tmp_path):
    path, rows = tmp_path / "notes", frames()
    first = add(path, rows[:1], NOTE)
    last = add(path, rows[:2], dict(kind="review", parent=first["id"], reason="等待战报", verdict="defer"))
    before = path.read_bytes()
    reloaded = frames()
    for row in reloaded:
        row["scope"][1] = 3
    for wrong in (reloaded, rows[:1], [rows[0], reloaded[1]], [rows[0], dict(rows[1], solver={})]):
        with pytest.raises(ValueError):
            add(path, wrong, NOTE)
        assert path.read_bytes() == before
    for invalid in ([last], [first, dict(last, reason="已获胜")], [first, first]):
        path.write_text("".join(json.dumps(row) + "\n" for row in invalid))
        with pytest.raises(ValueError):
            entries(path, rows)
    path.write_bytes(before[:-1])
    with pytest.raises(ValueError):
        add(path, rows, NOTE)
    assert path.read_bytes() == before[:-1]


@pytest.mark.parametrize("override", [
    dict(reason=" "), dict(level="C"), dict(choice=None), dict(due=188), dict(due=True),
    dict(city=False), dict(item=" "), dict(alternatives="未做"), dict(alternatives=[""]),
    dict(verdict="close"), dict(parent="missing"), dict(submitted=True), dict(sequence=4),
])
def test_invalid_declarations_are_not_appended(tmp_path, override):
    path = tmp_path / "notes"
    with pytest.raises(ValueError):
        add(path, frames()[:1], dict(NOTE, **override))
    assert entries(path, frames()) == []


@pytest.mark.parametrize("verdict", ["keep", "defer", "close"])
def test_review_preserves_commitments_and_overdue_reminders(tmp_path, verdict):
    path, rows = tmp_path / "notes", frames()
    first = add(path, rows[:1], NOTE)
    review = dict(kind="review", parent=first["id"], reason="复核原决定", verdict=verdict)
    for patch in (dict(choice="改做科研"), dict(level="B"), dict(expected="不再增援"),
                  dict(reconsider="停战"), dict(alternatives=["撤兵"]), dict(city=42),
                  dict(item=None), dict(due=193 if verdict == "close" else None)):
        with pytest.raises(ValueError):
            add(path, rows, dict(review, **patch))
    result = add(path, rows, review)
    assert result["due"] == (None if verdict == "close" else 191)
    assert entries(path, rows) == [first, result]


def test_revision_requires_a_new_choice_and_retires_the_old_deadline(tmp_path):
    path, rows = tmp_path / "notes", frames()
    first = add(path, rows[:1], NOTE)
    review = dict(kind="review", parent=first["id"], reason="军情变化", verdict="revise")
    with pytest.raises(ValueError):
        add(path, rows, dict(review, choice=" 提前增援 "))
    revised = add(path, rows, dict(review, choice="暂缓增援"))
    assert revised["due"] is None
    assert entries(path, rows)[-1] == revised


def test_only_major_decisions_require_a_distinct_alternative(tmp_path):
    path, rows = tmp_path / "notes", frames()
    note = {key: value for key, value in NOTE.items() if key != "alternatives"}
    for invalid in (note, dict(note, alternatives=[]), dict(note, alternatives=[" 提前增援 "])):
        with pytest.raises(ValueError):
            add(path, rows[:1], invalid)
    first = add(path, rows[:1], dict(note, level="B"))
    assert first["alternatives"] == []
    later = add(path, rows, dict(kind="review", parent=first["id"], reason="推迟", verdict="defer", due=193))
    assert entries(path, rows)[-1] == later and later["due"] == 193
