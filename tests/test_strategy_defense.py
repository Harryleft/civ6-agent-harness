import pytest

from scripts.civ_learn.production import BOW, CAMPUS, SPEAR, decide
from scripts.civ_strategy.defense import policy
from scripts.civ_strategy.strategy import VERSIONS, advise
from test_civ_learn import production_frame


def _choose(frame, version, previous=None):
    intent, preferences = policy(frame, version, previous)
    output = advise(frame, version, preferences, previous, intent)
    assert output["submitted"] is False and output["solver"]["status"] == "optimal"
    choice, = output["solver"]["first_decisions"]
    return output["state"], choice["choice"]


def _frame():
    frame = production_frame()
    frame["sections"]["units"]["data"] = []
    frame["sections"]["threats"]["data"] = []
    return frame


def test_baseline_and_intent_persistence_until_threat_clears():
    frame = _frame()
    state, first = _choose(frame, "S0")
    assert "intent" not in state and first.split(":")[-1] == decide(frame, "v0")["choice"] == CAMPUS
    previous, first = _choose(frame, "S1")
    assert first == "produce:UNIT:" + BOW
    assert _choose(frame, "S2")[1] == first
    for p in frame["sections"]["victory"]["data"]["players"]:
        if p["player_id"]:
            p["military_strength"] = 150
    assert _choose(frame, "S1")[1].endswith(CAMPUS)
    state, second = _choose(frame, "S1", previous)
    assert first == second and state["intent"] == previous["intent"]
    for p in frame["sections"]["diplomacy"]["data"]:
        p["diplomatic_state"] = "ALLIED"
    revised, last = _choose(frame, "S1", state)
    assert "revise" in revised["events"] and last.endswith(CAMPUS)


def test_visible_science_clock_requires_time_to_finish_and_cannot_override_war():
    frame = _frame()
    victory = frame["sections"]["victory"]["data"]
    rival = victory["players"][1]
    rival.update(science_vp_needed=25, science_vp=20, science_rate=1)
    assert _choose(frame, "S1")[1].endswith(BOW)
    state, choice = _choose(frame, "S2")
    assert state["race"]["deadline"] == 5 and choice.endswith(CAMPUS)
    rival["science_vp"] = 21
    assert _choose(frame, "S2")[1].endswith(BOW)
    rival["science_vp"] = 20
    victory["enabled_victories"].remove("VICTORY_TECHNOLOGY")
    assert policy(frame, "S2", None) == policy(frame, "S1", None)
    victory["enabled_victories"].append("VICTORY_TECHNOLOGY")
    frame["sections"]["diplomacy"]["data"][0]["is_at_war"] = True
    assert _choose(frame, "S2")[1].endswith(BOW)
    assert _choose(frame, "S0")[1].split(":")[-1] == decide(frame, "v0")["choice"]


@pytest.mark.parametrize("queue,remaining,switch", [(None, 4, False), (2, 4, False), (1, 1, False), (1, 4, True)])
def test_switch_only_for_verified_single_order_and_faster_relief(queue, remaining, switch):
    frame = _frame()
    city = frame["sections"]["cities"]["data"]["cities"][0]
    city.update(currently_building=CAMPUS, production_turns_left=remaining, queue_size=queue)
    assert all(_choose(frame, v)[1] == "keep:" + CAMPUS for v in VERSIONS)
    frame["sections"]["diplomacy"]["data"][0]["is_at_war"] = True
    assert all(_choose(frame, v)[1] == "keep:" + CAMPUS for v in VERSIONS[:-1])
    state, choice = _choose(frame, "S3")
    assert choice == ("produce:UNIT:" + SPEAR if switch else "keep:" + CAMPUS)
    paths = state["path"]["paths"]
    assert paths["immediate"]["duration"] == 1 and paths["defer"]["duration"] == remaining + 1
    assert paths["defer"]["critical"] == [CAMPUS, SPEAR]
