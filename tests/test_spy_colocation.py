"""Three simultaneous agents at Kumasi, plus the staggered arrivals in FZ127."""
import asyncio
import json

import pytest

from civ_api import GameState
from test_domain_batch import SAMPLE


def rows():
    line = SAMPLE.with_name("FZ253-spies.txt").read_text(encoding="utf-8")
    return json.loads(line.split("|", 1)[1])["rows"]


def read(records):
    class Captured:
        async def execute_write(self, code):
            return ["SPY_JSON|" + json.dumps(dict(schema_version=2, rows=records, row_count=len(records)))]

    return asyncio.run(GameState(Captured()).get_spies())


def test_colocation_is_valid_for_different_agents_and_staggered_arrivals():
    data = rows()
    assert len(read(data)) == 3
    data[2:4] = [
        ["OFFMAP_SPY", "费米", 17, 32, 1, 228, "库马西", 4],
        ["OFFMAP_SPY", "哈马迪", 17, 32, 2, 229, "库马西", 4],
    ]
    assert sorted(s.return_turn for s in read(data) if s.unit_id is None) == [228, 229]


@pytest.mark.parametrize("name,owner", [("库马西", 2), ("塔鲁加", 4), ("none", -1)])
@pytest.mark.parametrize("travelling", [True, False])
def test_same_plot_cannot_be_reported_as_two_stations(name, owner, travelling):
    data = rows()
    if travelling:
        data[2] = ["OFFMAP_SPY", "费米", 17, 32, 1, 229, name, owner]
    else:
        data[2][8:10] = [name, owner]
    with pytest.raises(ValueError):
        read(data)


@pytest.mark.parametrize("mutation", ["missing_census", "no_headers", "mixed_coordinates", "double_escape"])
def test_partial_native_roster_is_not_a_complete_status(mutation):
    data = rows()
    if mutation == "missing_census":
        data.pop()
    elif mutation == "no_headers":
        data = [["OFFMAP_SPY", "费米", 17, 32, 1, 229, "库马西", 4]]
    elif mutation == "mixed_coordinates":
        data[2][3] = -9999
        data[2][8:16] = ["none", -1, [], "none", "in_transit", [], [], {}]
    else:
        for spy in data[2:4]:
            spy[10:16] = [[], "none", "escaping", [], [], {}]
    with pytest.raises(ValueError):
        read(data)


def handan(n):
    line = SAMPLE.with_name(f"GA{n}-spies.txt").read_text(encoding="utf-8")
    return json.loads(line.split("|", 1)[1])["rows"]


def test_same_station_can_offer_two_agents_a_choice_before_either_commits():
    for n in (114, 133, 152):
        assert len(read(handan(n))) == 3


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("mutation", ["stale_offer", "duplicate_assignment"])
def test_occupied_listening_post_is_exclusive_on_its_plot(mutation, reverse):
    data = handan(133)
    if mutation == "stale_offer":
        data[2] = handan(114)[2]
    else:
        data[2] = handan(152)[2]
        data[2][11] = "LISTENING_POST"
    if reverse:
        data[2:4] = reversed(data[2:4])
    with pytest.raises(ValueError):
        read(data)


@pytest.mark.parametrize("other", ["FOMENT_UNREST", "NEUTRALIZE_GOVERNOR", "stale_offer"])
def test_handan_governor_is_exclusive_but_different_missions_can_coexist(other):
    # GP47→60→66→79: both can initially select the governor. After the first
    # commitment only the different city-centre mission remains available.
    data = handan(114)
    data[2][10:17] = [[], "NEUTRALIZE_GOVERNOR", "on_mission", [], [], {}, 239]
    if other != "stale_offer":
        data[3][10:17] = [[], other, "on_mission", [], [], {}, 239]
    if other == "FOMENT_UNREST":
        assert len(read(data)) == 3
    else:
        with pytest.raises(ValueError):
            read(data)
