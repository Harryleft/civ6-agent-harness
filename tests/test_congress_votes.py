"""Validate explicit vote input before the fake connection can send any Lua."""

import asyncio

import pytest

from civ_api import GameState
from test_congress_eligibility import CongressConn


VOTE = {"hash": -513644209, "option": 2, "target": 7, "votes": 3}


class FakeConn:
    def __init__(self):
        self.calls = []

    async def execute_write(self, lua):
        self.calls.append(lua)
        return ["OK:WC_VOTER_REGISTERED"]


@pytest.mark.parametrize("votes", [None, {}, "[]", [None], [1]])
def test_empty_or_non_object_votes_never_reach_connection(votes):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes(votes))
    assert conn.calls == []


@pytest.mark.parametrize(("field", "value"), [
    ("hash", "-513644209"), ("hash", True), ("hash", 1.0),
    ("option", 0), ("option", 3), ("option", True), ("option", "1"),
    ("votes", 0), ("votes", -1), ("votes", 1.5), ("votes", True),
    ("target", None), ("target", []), ("target", True), ("target", -1),
    ("target", ""), ("target", "A\nB"),
])
def test_invalid_values_never_send(field, value):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes([VOTE | {field: value}]))
    assert conn.calls == []


@pytest.mark.parametrize(("target", "expected"), [(0, 0), (2, 2), ("YIELD_SCIENCE", 0), ('DISTRICT_"QUOTED"', 2)])
def test_non_player_target_accepts_query_index_or_escaped_raw_value(target, expected):
    conn = CongressConn({}, stage="STAGE1", resolutions=[
        {"Type": 13, "PossibleTargets": ["YIELD_SCIENCE", "YIELD_FOOD", 'DISTRICT_"QUOTED"']},
    ])
    asyncio.run(GameState(conn).queue_wc_votes([VOTE | {"hash": 13, "target": target}]))
    assert conn.operations[0][1] == "vote"
    assert conn.operations[0][2]["target"] == expected


@pytest.mark.parametrize("key", ["hash", "option", "target", "votes", "opt\\u0069on"])
def test_duplicate_fields_in_nested_ballot_do_not_change_a_vote(key):
    from civ_api import validate_arguments
    raw = '[{"' + key + '":2,"hash":13,"option":1,"target":0,"votes":1}]'
    assert validate_arguments("queue_wc_votes", {"votes": raw})


@pytest.mark.parametrize("field,value", [
    ("target", "  "), ("target", "abc\ud800"), ("target", 2**53+1),
    ("hash", -(2**31)-1), ("hash", 2**32), ("votes", 2**53+1),
])
def test_unrepresentable_native_votes_fail_before_registration(field, value):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes([VOTE | {field: value}]))
    assert not conn.calls


@pytest.mark.parametrize("key", ["bad", "WC_TEST_-1_NONE; favor=0/0", "WC_; x_-1_NONE", "WC_\udc00_-1_NONE"])
def test_proposal_key_must_round_trip_the_allocation_wire(key):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes([dict(proposal_key=key, votes=1, option=1)]))
    assert not conn.calls
