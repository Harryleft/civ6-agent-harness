import copy
import json

import pytest

from civ_api import lua as lq


def frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def path_row():
    return [
        "PATH", 1, 2, 1, ["(17,19)", "(18,18)"], "native", [1, 2],
        2, 1, True, False, True, 16384, "",
    ]


def test_inconsistent_json_path_retains_facts_without_certifying_turns():
    row = path_row()
    row[10] = True
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", [row]))
    assert result.turns is None
    assert result.moved_into_zoc is True and result.movement_moves_remaining == 1


@pytest.mark.parametrize("rows", [[], [path_row(), path_row()], [path_row()[:-1]]])
def test_missing_or_malformed_json_path_is_unknown(rows):
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", rows))
    assert result.turns is None and result.total_tiles == 0


def threat_row():
    return ["THREAT", "UNIT|ARCHER", 8, 12, 80, 100, 25, 25, 2, 10, "Zan|zibar", True, 5]


def builder_rows(ready=None):
    return [
        ["TASK", "high", 1, 0, "IMPROVEMENT_MINE", "IRON", "strategic", "Kish|North", 65537, 2, "PREREQUISITE_TECH_LOCKED"],
        ["BUILDER", 65537, 1, 0, 0, 3, 2, ready],
        ["RESOURCE_VISIBILITY", False],
    ]


def test_json_builder_defaults_and_partial_rows_are_retained():
    rows = builder_rows()
    visibility_missing = lq.parse_builder_tasks(frame("BUILDERS_JSON", rows[:1]))
    assert visibility_missing.resource_visibility_known is None
    malformed = copy.deepcopy(rows)
    malformed[0] = malformed[0][:-1]
    partial = lq.parse_builder_tasks(frame("BUILDERS_JSON", malformed))
    assert partial.tasks == [] and len(partial.builders) == 1
    assert partial.resource_visibility_known is False


def test_malformed_builder_rows_cannot_certify_an_empty_territory():
    from civ_api import narrate_builder_tasks
    rows = [["TASK", "truncated"], ["BUILDER", 65537], ["RESOURCE_VISIBILITY", True]]
    report = narrate_builder_tasks(lq.parse_builder_tasks(frame("BUILDERS_JSON", rows)))
    assert "incomplete" in report
    assert "No improvement candidates identified in your territory" not in report
    assert "No builders with charges available" not in report


@pytest.mark.parametrize("fault", ["duplicate", "wrong_slot", "missing", "no_charges", "negative_distance",
                                    "remote", "busy", "wrong_tile"])
def test_builder_tasks_require_consistent_unit_evidence(fault):
    rows = builder_rows(True)
    task, builder, _ = rows
    if fault == "duplicate": rows.append(builder.copy())
    if fault == "wrong_slot": builder[2] = 2
    if fault == "missing": rows.remove(builder)
    if fault == "no_charges": builder[5] = 0
    if fault == "negative_distance": task[9] = -1
    if fault in ("remote", "busy", "wrong_tile"):
        task[10] = "NATIVE_CURRENT_TILE_ELIGIBLE"
        if fault != "remote": task[9] = 0
        if fault != "wrong_tile": builder[3] = task[2]
        if fault == "busy": builder[7] = False
    report = lq.parse_builder_tasks(frame("BUILDERS_JSON", rows))
    assert not report.rows_complete and not report.tasks
    if fault in ("duplicate", "wrong_slot", "no_charges"):
        assert not report.builders


def test_lost_builder_or_task_rows_are_detectable_on_native_wire():
    from test_resource_hint_visibility import ResourceConn
    conn = ResourceConn()
    conn.advice()
    payload = json.loads(next(r.split("|", 1)[1] for r in conn.rows if r.startswith("BUILDERS_JSON|")))
    payload["rows"].pop(0)
    with pytest.raises(ValueError):
        lq.parse_builder_tasks(["BUILDERS_JSON|" + json.dumps(payload)])
