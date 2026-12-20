"""Cross-check player evidence using the recorded CL260 Russia and Scotland panel."""
import json

import pytest

from civ_api import parse_diplomacy_response
from test_domain_batch import sample


def contacts():
    return json.loads(sample()["diplomacy"][0].split("|", 1)[1])["rows"]


def read(rows):
    return parse_diplomacy_response(["DIPLOMACY_JSON|" + json.dumps(
        dict(schema_version=2, row_count=len(rows), rows=rows))])


def row(rows, tag, player):
    found, = (entry for entry in rows if entry[:2] == [tag, player])
    return found


@pytest.mark.parametrize("tag,player,index,value", [
    ("CIV", 1, 10, True),        # Embassy already present, same action offered.
    ("CIV", 1, 6, "WAR"),       # No bilateral war.
    ("CIV", 2, 6, "NEUTRAL"),   # A research alliance remains on the child row.
    ("ALLIANCE", 2, 2, " "),    # A blank type would be displayed as an alliance.
])
def test_contact_and_its_details_must_describe_the_same_relation(tag, player, index, value):
    rows = contacts()
    assert len(read(rows)) == 3
    row(rows, tag, player)[index] = value
    with pytest.raises(ValueError):
        read(rows)


def test_counted_diplomacy_frame_cannot_omit_a_met_players_city_census():
    rows = contacts()
    rows.remove(row(rows, "CIVCITIES", 1))
    with pytest.raises(ValueError):
        read(rows)


def test_local_defensive_pact_cannot_survive_war_with_its_counterpart():
    rows = contacts()
    rows.remove(row(rows, "ALLIANCE", 2))
    row(rows, "CIV", 2)[5:7] = [True, "WAR"]
    with pytest.raises(ValueError):
        read(rows)
    rows.remove(["PACT", 2, "DEFENSIVE"])
    # Russia's independent defensive pact with Scotland may remain in force.
    assert read(rows)[1].defensive_pacts == [1]


@pytest.mark.parametrize("action", ["ALLIANCE_RESEARCH", "ALLIANCE_MILITARY"])
def test_typed_alliance_requires_the_friendship_used_by_native_eligibility(action):
    rows = contacts()
    row(rows, "ACTIONS", 1)[2] = [action]
    with pytest.raises(ValueError):
        read(rows)
    row(rows, "CIV", 1)[6] = "DECLARED_FRIEND"
    assert read(rows)[0].available_actions == [action]


@pytest.mark.parametrize("action", ["DECLARE_FORMAL_WAR", "DECLARE_SURPRISE_WAR"])
def test_a_new_declaration_cannot_be_offered_against_an_ally(action):
    rows = contacts()
    rows.append(["ACTIONS", 2, [action]])
    with pytest.raises(ValueError):
        read(rows)
