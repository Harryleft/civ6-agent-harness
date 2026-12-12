"""Compare recorded transitions, including changes within one turn. No game transport."""
from hashlib import sha256
import json
from pathlib import Path

from test_domain_batch import CITIES, SAMPLE, check_shared_facts, parse_sections, readers, unpack

# Select the related rows only. The full native receipts are verified by scan.py.
SERIES = SAMPLE.with_name("domain-transitions.json")
POINTS = [("CM", 127), ("CM", 210), ("CM", 274), ("CN", 41), ("CN", 55)]


OVERLAP = SAMPLE.with_name("domain-overlap.json")
LATE_POINTS = [("CY", 175), ("CY", 251), *(("DA", i) for i in (61, 74, 116, 171, 343, 421, 449))]


MISSIONS = SAMPLE.with_name("domain-missions.json")
MISSION_POINTS = [("DC", 96), ("DC", 244), *(("DE", i) for i in (37, 83, 134, 176, 242, 315, 348, 382)),
                  ("DF", 73), ("DF", 178), ("DF", 220)]


ESCAPE = SAMPLE.with_name("domain-escape.json")
ESCAPE_POINTS = [("DH", n) for n in (13, 47, 281, 316, 351, 479, 563, 617)]


EGYPT = SAMPLE.with_name("domain-egypt.json")
EGYPT_POINTS = [("DL", n) for n in (499, 521, 588, 613)]
EGYPT_CITIES = [*CITIES, 262147]
PARTNERS = [1, 2, 3]


def project(index, sources=POINTS, item="UNIT_CULTIST", cities=CITIES, partners=()):
    points = []
    selected = readers(cities, partners)
    for session, seq in sources:
        path = Path(f".scratch/civ6/AdvancedSeven-20261212-{session}/debug.jsonl")
        raw = next(line for line in path.read_bytes().splitlines() if json.loads(line)['sequence'] == seq)
        cell = json.loads(raw)
        digest = sha256(raw).hexdigest()
        assert index[session, seq] == digest and cell["tool"] == "run_lua" and not cell["is_error"]
        (world, turn), frames = unpack(cell["result"]["content"][0]["text"], selected)
        check_shared_facts(parse_sections(selected, frames))
        for city in cities:
            key = f"production_{city}"
            frames[key] = [row for row in frames[key] if f"|{item}|" in row]
        points.append(dict(source=f"{session}{seq}", digest=digest, world=list(world), turn=turn, frames=frames))
    return points


def test_trajectory():
    selected = readers(CITIES)
    points = json.loads(SERIES.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in POINTS]
    assert all(p['world'] == points[0]['world'] for p in points)
    assert [p['turn'] for p in points] == [212, 212, 213, 213, 213]
    observations = []
    for p in points:
        frames = p['frames']
        assert frames.keys() == selected.keys()
        # Production is a projection. Never present this as the full city list.
        observations.append({key: selected[key][1](rows) for key, rows in frames.items()})
    a, travel, arrival, promoted, bought = observations
    assert all(next(c for c in state['diplomacy'] if c.player_id == 2).defensive_pact_with_us for state in observations)
    assert [s["congress"].turns_until_next for s in observations] == [10, 10, 9, 9, 9]
    assert [(s["envoys"].tokens_available, s["envoys"].city_states[0].effective_envoys)
            for s in observations] == [(20, 10), (20, 10), (20, 12), (19, 13), (19, 13)]

    original, = a["spies"]
    moving, = travel["spies"]
    assert moving.unit_id is None and moving.status == 'in_transit' and moving.return_turn == 213
    assert len(arrival['spies']) == 2
    returned, = [s for s in arrival["spies"] if s.name == original.name == moving.name]
    assert returned.unit_id != original.unit_id and returned.city_name == moving.city_name
    assert {s.unit_id: s.status for s in promoted["spies"]} == {returned.unit_id: 'on_mission', 1572877: 'idle'}
    assert bought["spies"] == promoted["spies"]
    for city in CITIES:
        key = f"production_{city}"
        assert not arrival[key]
        quotes = []
        for state in (promoted, bought):
            item, = state[key]
            assert item.item_name == "UNIT_CULTIST" and item.can_produce is False
            faith, = [q for q in item.purchases if q.currency == 'YIELD_FAITH']
            quotes.append(faith)
        before, after = quotes
        assert before.can_purchase and before.cost == 100
        assert before.balance - after.balance == before.cost
        assert after.cost == 110 and after.can_purchase == (city != 196610)


def test_alliance_envoys_and_spy_overlap():
    selected = readers(CITIES)
    points = json.loads(OVERLAP.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in LATE_POINTS]
    assert all(p["world"] == ["CIVILIZATION_GRAN_COLOMBIA", -435812224, 0] for p in points)
    assert [p["turn"] for p in points] == [227, 227, 228, 228, 229, 229, 230, 231, 231]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    for i, state in enumerate(states):
        scotland, = [c for c in state["diplomacy"] if c.player_id == 2]
        assert scotland.alliance_type == (None if i == 0 else "ECONOMIC")
        assert scotland.defensive_pact_with_us == (i > 0)
        assert state["congress"].turns_until_next == 242 - points[i]["turn"]
        assert state["congress"].favor == (3 if i < 2 else 0)
        captive, = [s for s in state["spies"] if hasattr(s, "holder")]
        assert (captive.owner, captive.holder, captive.name_index) == (1, 0, 20)
        v, = [c for c in state["envoys"].city_states if c.player_id == 6]
        assert (v.effective_envoys, v.suzerain_id) == ([(4, 3)] * 2 + [(7, -1)] + [(8, 0)] * 6)[i]
    assert [s["envoys"].tokens_available for s in states] == [17, 17, 14, 13, 16, 16, 13, 13, 13]

    def agent(i, name):
        spy, = [s for s in states[i]["spies"] if s.name == name]
        return spy

    old, transit, arrived, assigned = (agent(i, "韦森特") for i in (4, 5, 7, 8))
    assert old.status == "idle" and old.unit_id == 1507330
    assert transit.unit_id is None and transit.return_turn == 231
    assert (arrived.city_owner, arrived.x, arrived.y) == (1, 44, 28)
    assert assigned.unit_id == arrived.unit_id == 1900553
    assert "GAIN_SOURCES" in arrived.available_ops and assigned.current_mission == "GAIN_SOURCES"
    assert agent(6, "弗朗西斯卡").status == "idle"
    assert agent(8, "弗朗西斯卡").current_mission == "COUNTERSPY"
    recruit = agent(7, "弗朗西斯科")
    assert recruit.unit_index == old.unit_index and recruit.unit_id != old.unit_id
    assert agent(8, recruit.name) == recruit and recruit.status == "idle"

    def training(i, city):
        order, = states[i][f"production_{city}"]
        assert order.item_name == "UNIT_SPY"
        return order.cost, order.production_progress

    # Same item, different local prices. Full reads are validated before projection.
    assert training(6, 131073) == (187, 180) and training(7, 131073) == (225, 0)
    assert training(6, 196610) == (187, 53) and training(7, 196610) == (225, 86)
    assert training(7, 65536) == (187, 0)


def test_spy_training_and_concurrent_assignments():
    points = json.loads(MISSIONS.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in MISSION_POINTS]
    assert [p["turn"] for p in points] == [231, 233, 234, 235, 235, 236, 237, 238, 238, 239, 240, 241, 241]
    selected = readers(CITIES)
    rosters = []
    for i, point in enumerate(points):
        assert point["world"] == ["CIVILIZATION_GRAN_COLOMBIA", -435812224, 0]
        state = {k: selected[k][1](v) for k, v in point["frames"].items()}
        assert state["congress"].turns_until_next == 242 - point["turn"]
        assert state["congress"].favor == [0, 0, 0, 3, 3, 6, 8, 8, 8, 11, 13, 16, 16][i]
        assert {c.player_id: c.diplomatic_state for c in state["diplomacy"]} == {
            1: "DENOUNCED", 2: "ALLIED", 3: "DENOUNCED"}
        v, = [c for c in state["envoys"].city_states if c.player_id == 6]
        assert (state["envoys"].tokens_available, v.effective_envoys, v.suzerain_id) == (
            [(13, 8, 0)] * 6 + [(16, 8, 0), (16, 8, -1)] + [(15, 9, 0)] * 5)[i]
        agents = [s for s in state["spies"] if not hasattr(s, "holder")]
        rosters.append({s.unit_id: s for s in agents})
        # The three cities initially have orders. Only cities still training spies
        # list UNIT_SPY, and their native prices can change after recruitment.
        orders = [o for city in CITIES for o in state[f"production_{city}"]]
        assert len(rosters[-1]) == len(agents) == 6 - len(orders)
        assert all(o.item_name == "UNIT_SPY" and o.cost == (225 if i < 5 else 262 if i < 9 else 300)
                   for o in orders)
    assert rosters[1][None].return_turn == 234
    assert rosters[2][2097162].current_mission == "GAIN_SOURCES"
    assert rosters[3][2162703].status == "idle" and rosters[4][2162703].current_mission == "COUNTERSPY"
    assert all(rosters[7][u].status == "idle" for u in (2097162, 1703949))
    assert [(rosters[8][u].city_owner, rosters[8][u].current_mission) for u in (2097162, 1703949)] == [
        (1, "LISTENING_POST"), (0, "COUNTERSPY")]
    assert rosters[11][2293777].status == "idle"
    assert [(rosters[12][u].x, rosters[12][u].current_mission) for u in (1703949, 2293777)] == [
        (33, "COUNTERSPY"), (36, "COUNTERSPY")]


def test_operation_escape_return_and_redeployment():
    points = json.loads(ESCAPE.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in ESCAPE_POINTS]
    assert [p["turn"] for p in points] == [243, 243, 246, 247, 247, 249, 249, 250]
    selected = readers(CITIES)
    agents = []
    for i, point in enumerate(points):
        assert point["world"] == ["CIVILIZATION_GRAN_COLOMBIA", -435812224, 0]
        state = {k: selected[k][1](v) for k, v in point["frames"].items()}
        assert state["congress"].favor == [19, 19, 2, 5, 5, 11, 11, 14][i]
        assert state["envoys"].tokens_available == (15 if i < 2 else 18)
        agent, = [s for s in state["spies"] if s.name == "弗朗西斯科"]
        agents.append(agent)
        repairs = [(o.repair_x, o.repair_y) for o in state["production_196610"] if o.is_repair]
        assert repairs == ([(30, 9)] if i in (2, 7) else [])
    idle, started, running, escaping, returning, home, moving, arrived = agents
    assert idle.mission_targets["STEAL_TECH_BOOST"] == [[43, 25]]
    assert idle.unit_id == started.unit_id == running.unit_id == escaping.unit_id == 2097162
    assert started.current_mission == running.current_mission == "STEAL_TECH_BOOST"
    assert (started.x, started.y) == (43, 25)
    assert escaping.is_escaping and set(escaping.escape_routes) == {"DISTRICT_HARBOR", "DISTRICT_CITY_CENTER"}
    assert returning.unit_id is moving.unit_id is None
    assert (returning.return_turn, moving.return_turn) == (249, 250)
    assert (home.unit_id, home.rank, home.xp, home.city_owner) == (2490378, 1, 15, 0)
    assert (arrived.unit_id, arrived.rank, arrived.xp, arrived.city_owner) == (2555914, 2, 15, 1)
    assert arrived.mission_targets["STEAL_TECH_BOOST"] == [[43, 25]]


def test_congress_with_concurrent_arrival_and_spy_training():
    selected = readers(EGYPT_CITIES, PARTNERS)
    points = json.loads(EGYPT.read_text())
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in EGYPT_POINTS]
    assert all(p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0] for p in points)
    assert [p["turn"] for p in points] == [221, 222, 223, 223]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    assert [(s["congress"].turns_until_next, s["congress"].favor) for s in states] == [
        (1, 112), (0, 115), (19, 60), (19, 60)]
    for state in states:
        check_shared_facts(state)
        assert state["envoys"].city_states[0].effective_envoys == 6
        china = state["trade_1"]
        # City IDs are scoped to the owner. Both destinations carry ID 196610.
        own, = [c for c in china.our_cities if c.city_id == 196610]
        foreign, = [c for c in china.their_cities if c.city_id == 196610]
        assert (own.name, foreign.name) == ("底比斯", "邯郸")
        civ, = [c for c in state["diplomacy"] if c.player_id == 1]
        visible, = [c for c in civ.visible_cities if (c.x, c.y) == (23, 29)]
        assert (foreign.name, foreign.population) == (visible.name, visible.population)
    for state in states[:2]:
        moving, = state["spies"]
        assert (moving.name, moving.unit_id, moving.return_turn) == ("阿梅斯", None, 223)
    for state in states[2:]:
        assert {(s.unit_id, s.city_owner, s.city_name) for s in state["spies"]} == {
            (1769472, 0, "底比斯"), (1703947, 1, "邯郸")}
    assert [s["production_196610"][0].cost for s in states] == [150, 150, 187, 187]
    available = {s.unit_id: s.mission_targets for s in states[2]["spies"]}
    for spy in states[3]["spies"]:
        assert [spy.x, spy.y] in available[spy.unit_id][spy.current_mission]
        assert spy.current_mission == ("COUNTERSPY" if spy.city_owner == 0 else "GAIN_SOURCES")


if __name__ == "__main__":
    index = {(r['session'], r['sequence']): r["raw_line_sha256"]
             for r in map(json.loads, SAMPLE.with_name("live-receipts.jsonl").read_text().splitlines())}
    for path, points in ((SERIES, project(index)), (OVERLAP, project(index, LATE_POINTS, "UNIT_SPY")),
                         (MISSIONS, project(index, MISSION_POINTS, "UNIT_SPY")),
                         (EGYPT, project(index, EGYPT_POINTS, "UNIT_SPY", EGYPT_CITIES, PARTNERS)),
                         (ESCAPE, project(index, ESCAPE_POINTS, "DISTRICT_THEATER"))):
        if path.exists():
            assert json.loads(path.read_text()) == points
        else:
            path.write_text(json.dumps(points, ensure_ascii=False, indent=2) + "\n")
    test_trajectory()
    test_alliance_envoys_and_spy_overlap()
    test_spy_training_and_concurrent_assignments()
    test_operation_escape_return_and_redeployment()
    test_congress_with_concurrent_arrival_and_spy_training()
    print("Verified 39 live observations against raw receipts")
