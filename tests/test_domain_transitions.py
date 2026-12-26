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
INTEL = SAMPLE.with_name("domain-intelligence.json")
INTEL_POINTS = [("DP", n) for n in (57, 83, 121, 179, 218)]
AMANI = SAMPLE.with_name("domain-amani.json")
AMANI_POINTS = [("DP", n) for n in (761, 786, 801, 841, 962)]
TRANSFER = SAMPLE.with_name("domain-transfer.json")
TRANSFER_POINTS = [("DQ", n) for n in (133, 155, 246, 303, 326, 362, 419, 440, 467, 565)]


INDONESIA = SAMPLE.with_name("domain-indonesia.json")
INDONESIA_POINTS = [("DS", n) for n in (39, 46, 61, 71, 117, 212, 240, 279, 302, 353, 375, 388, 474, 677, 715, 752, 767, 796)]
INDONESIA_POINTS.extend([("DT", 13), ("DT", 23)])


SESSION = SAMPLE.with_name("domain-indonesia-congress.json")
SESSION_POINTS = [("DU", n) for n in (121, 236, 266, 288, 314, 377)]
RETURN = SAMPLE.with_name("domain-indonesia-return.json")
RETURN_POINTS = [("DV", n) for n in (140, 155, 195, 260, 348, 444, 501, 529)]
FLOOD = SAMPLE.with_name("domain-indonesia-flood.json")
FLOOD_POINTS = [("DW", n) for n in (36, 69, 105)]
FLOOD_POINTS.extend(("DX", n) for n in (34, 80, 126, 158, 200, 250, 290, 366, 449, 512, 548, 564))
FLOOD_POINTS.extend(("DY", n) for n in (163, 237, 277, 298))
FLOOD_POINTS.extend(("DZ", n) for n in (18, 52, 77, 199))
FLOOD_POINTS.extend(("EA", n) for n in (170, 248, 265, 307))
FLOOD_POINTS.extend(("EB", n) for n in (63, 135, 167))
FLOOD_POINTS.extend(("EC", n) for n in (16, 57, 244, 313, 339, 354, 418, 442))
FLOOD_ITEMS = ("DISTRICT_COMMERCIAL_HUB", "BUILDING_MARKET", "BUILDING_BANK",
               "PROJECT_SEND_AID", "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB",
               "DISTRICT_HARBOR", "BUILDING_LIGHTHOUSE", "BUILDING_SHIPYARD", "DISTRICT_ENTERTAINMENT_COMPLEX",
               "BUILDING_ARENA", "BUILDING_ZOO", "UNIT_MEDIC", "UNIT_TRADER")
MALI = SAMPLE.with_name("domain-mali-queues.json")
MALI_POINTS = [("EC", n) for n in (587, 597, 607, 663, 720, 747, 788, 813, 829, 858, 872, 913,
                                    978, 1018, 1057, 1084, 1119, 1171, 1235, 1254)]
MALI_POINTS += [('ED', n) for n in (10, 22, 72, 87, 101, 111)]
MALI_POINTS += [("EE", n) for n in (116, 154, 170, 217)]
MALI_ITEMS = ("DISTRICT_SUGUBA", "UNIT_SPY", "BUILDING_STOCK_EXCHANGE", "BUILDING_BANK", "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB")
SESSION_ITEMS = ("UNIT_SPY", "UNIT_SETTLER", "UNIT_BUILDER", "UNIT_MEDIC")


REPAIRS = SAMPLE.with_name("domain-mali-repairs.json")
REPAIR_POINTS = [("EE", 283), ("EE", 293)]
REPAIR_POINTS += [("EF", n) for n in (18, 60, 140, 192, 210, 242, 269, 341, 381, 431)]
REPAIR_POINTS += [("EG", n) for n in (10, 47, 121, 144, 184, 216, 260, 288, 336)]
REPAIR_ITEMS = (*MALI_ITEMS, "BUILDING_MARKET", "UNIT_TRADER", "PROJECT_ENHANCE_DISTRICT_HOLY_SITE")
MAYA = SAMPLE.with_name("domain-mali-maya.json")
MAYA_POINTS = [("EG", 464), ("EG", 488)]
MAYA_POINTS += [("EH", n) for n in (39, 78, 172, 227, 265, 284, 326, 435, 466, 514, 624, 661, 671)]
MAYA_POINTS += [("EI", n) for n in (184, 206, 237, 265, 300, 353)]


BENTZ = SAMPLE.with_name("domain-mali-bentz.json")
BENTZ_POINTS = [("EK", 13), ("EK", 50)]
BENTZ_POINTS += [("EM", n) for n in (22, 124, 169, 219, 242, 280, 317, 332, 345, 379, 408, 426, 464, 554)]
PLEDGE = SAMPLE.with_name("domain-mali-pledge.json")
PLEDGE_POINTS = [("EM", n) for n in (560, 575, 644, 662, 725, 744, 755, 803)]
PLEDGE_POINTS += [("EN", n) for n in (59, 74, 109, 198, 224)]
SPAIN = SAMPLE.with_name("domain-mali-spain.json")
SPAIN_POINTS = [("EN", n) for n in (334, 349, 372, 385, 463, 486, 496, 517, 532, 642)]
SPAIN_POINTS += [("EO", n) for n in (60, 139, 158, 210, 282, 320, 366, 388, 415)]
SPAIN_POINTS += [("EP", n) for n in (
    44, 121, 168, 229, 262, 291, 336, 374, 386, 425, 443, 458, 529, 542, 569, 679, 706, 735, 752, 815,
    849, 862, 917, 973, 1015, 1038, 1068, 1115, 1130, 1172, 1193, 1272, 1317, 1351, 1383, 1399, 1470,
    1573, 1594, 1615,
)]
# Terminal state is a held-out observation, outside the benchmark timelines.
FINAL_MALI = SAMPLE.with_name("terminal-mali.json")
FINAL_POINTS = [("ES", 15)]
LATE_MALI_ITEMS = (*REPAIR_ITEMS, "BUILDING_SEWER", "BUILDING_SHRINE", "BUILDING_TEMPLE", "DISTRICT_HOLY_SITE")
SPAIN_ITEMS = (*LATE_MALI_ITEMS, "PROJECT_SEND_AID", "BUILDING_GILDED_VAULT")


BALLOT_MALI = SAMPLE.with_name("ballot-mali.json")
BALLOT_POINTS = [("EV", n) for n in (311, 374, 388)]
BRANCH_MALI = SAMPLE.with_name("branch-mali.json")
BRANCH_POINTS = [("EV", n) for n in (107, 188, 211)]
BRANCH_ITEMS = (*SPAIN_ITEMS, "UNIT_SETTLER", "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB")
REVERSE = SAMPLE.with_name("reverse-mali.json")
REVERSE_POINTS = [("FA", 68), ("FA", 124)]
VOTING = SAMPLE.with_name("voting-mali.json")
VOTING_POINTS = [("EZ", n) for n in (187, 196, 210, 280)]
TWO_ROUTES = SAMPLE.with_name("two-routes-mali.json")
TWO_ROUTE_POINTS = [("EY", n) for n in (35, 58, 69, 80)] + [("EZ", n) for n in (10, 30, 56, 67, 96, 110)]
RELOAD_EGYPT = SAMPLE.with_name("repairs-egypt.json")
RELOAD_POINTS = [("FH", n) for n in (30, 67, 78, 92)]
EIFFEL = SAMPLE.with_name("eiffel-egypt.json")
EIFFEL_POINTS = [("FC", n) for n in (13, 24, 38, 64, 90, 107, 116, 142)]
EIFFEL_POINTS += [("FD", n) for n in (13, 29, 60, 74)]
EIFFEL_ITEMS = ("BUILDING_EIFFEL_TOWER", "BUILDING_TAJ_MAHAL", "UNIT_SPY", "DISTRICT_GOVERNMENT", "DISTRICT_COMMERCIAL_HUB")
GENEVA = SAMPLE.with_name("geneva-mali.json")
GENEVA_POINTS = [("EW", n) for n in (50, 73, 265, 314, 383, 431, 510, 595)]
GENEVA_POINTS.extend(("EX", n) for n in (30, 136, 188, 211))


def project(index, sources=POINTS, item="UNIT_CULTIST", cities=CITIES, partners=(), *, routes=False, governors=False, queues=False):
    points = []
    selected = readers(cities, partners, routes=routes, governors=governors, queues=queues)
    items = (item,) if isinstance(item, str) else item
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
            frames[key] = [row for row in frames[key] if any(f"|{kind}|" in row for kind in items)]
        points.append(dict(source=f"{session}{seq}", digest=digest, world=list(world), turn=turn, frames=frames))
    return points


def test_trajectory():
    selected = readers(CITIES)
    points = json.loads(SERIES.read_text(encoding="utf-8"))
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
    points = json.loads(OVERLAP.read_text(encoding="utf-8"))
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
    points = json.loads(MISSIONS.read_text(encoding="utf-8"))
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
    points = json.loads(ESCAPE.read_text(encoding="utf-8"))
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
    points = json.loads(EGYPT.read_text(encoding="utf-8"))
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


def test_occupied_district_pauses_intelligence_agency_without_losing_progress():
    selected = readers(EGYPT_CITIES, PARTNERS, routes=True)
    points = json.loads(INTEL.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in INTEL_POINTS]
    assert all(p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0] for p in points)
    assert [p["turn"] for p in points] == [229, 230, 231, 231, 232]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    for state in states:
        check_shared_facts(state)
        routes = state["routes"]
        assert (routes.active_count, routes.capacity, routes.occupied_slots) == (2, 2, 2)
        assert {(r.unit_id, r.route_origin, r.route_dest, r.origin_yields) for r in routes.traders} == {
            (1900557, "底比斯", "亚历山大", "Food:3 Prod:1 Gold:4 Faith:1"),
            (1966082, "亚历山大", "底比斯", "Food:2 Prod:2 Gold:4 Faith:1")}
    orders = [state["production_131073"][0] for state in states[:-1]]
    assert all(item.cost == 101 and item.base_cost == 290 for item in orders)
    assert [(item.production_progress, item.can_produce, item.turns) for item in orders] == [
        (76, True, 2), (96, True, 1), (96, False, None), (96, True, 1)]
    assert orders[2].production_reasons == ["所需区域被敌人占领。"]
    assert not orders[3].production_reasons
    assert not states[-1]["production_131073"]
    before = {s.unit_id for s in states[0]["spies"]}
    assert all({s.unit_id for s in state["spies"]} == before for state in states[:-1])
    assert {s.unit_id for s in states[-1]["spies"]} == before | {2031631}
    recruit, = [s for s in states[-1]["spies"] if s.unit_id == 2031631]
    assert (recruit.city_name, recruit.city_owner) == ("埃赫塔吞", 0)
    assert [11, 9] in recruit.mission_targets["COUNTERSPY"]


def egypt_states(path, sources, turns):
    selected = readers(EGYPT_CITIES, PARTNERS, routes=True)
    points = json.loads(path.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{i}" for s, i in sources]
    assert [p["turn"] for p in points] == turns
    states = []
    for p in points:
        assert p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0]
        assert p["frames"].keys() == selected.keys()
        state = {key: selected[key][1](rows) for key, rows in p["frames"].items()}
        check_shared_facts(state)
        states.append(state)
    return states


def test_amani_establishment_and_manual_envoy_have_distinct_costs():
    states = egypt_states(AMANI, AMANI_POINTS, [236, 237, 237, 238, 239])
    kumasi = []
    for state in states:
        envoys = state["envoys"]
        cs, = [x for x in envoys.city_states if x.player_id == 4]
        kumasi.append((envoys.tokens_available, cs.effective_envoys, cs.suzerain_id))
        assert state["routes"].active_count == 2
    assert kumasi == [(22, 7, 1), (22, 18, 0), (21, 20, 0), (21, 20, 0), (19, 20, 0)]
    assert {cs.player_id: cs.capital_city_id for cs in states[-1]["envoys"].city_states} == {4: 65536, 7: 65536}
    assert [s.unit_id for state in states for s in state["spies"] if s.name == "阿梅斯"] == [
        None, None, None, 2162699, 2162699]
    assert [(s.rank, s.current_mission) for state in states for s in state["spies"] if s.unit_id == 2097161] == [
        (1, "SIPHON_FUNDS")] * 4 + [(2, "STEAL_TECH_BOOST")]


def test_transfer_congress_production_and_spy_return():
    states = egypt_states(TRANSFER, TRANSFER_POINTS, [241, 241, 243, 243, 244, 245, 246, 246, 247, 248])
    for i, state in enumerate(states):
        envoys = state["envoys"]
        assert envoys.tokens_available == (22 if i < 7 else 21)
        assert {(x.player_id, x.capital_city_id): (x.effective_envoys, x.suzerain_id) for x in envoys.city_states} == {
            (4, 65536): (20, 0) if i == 0 else (8, 1),
            (7, 65536): (3, 3) if i < 6 else (10 if i == 6 else 12, 0)}
        # Only these recorded trade windows offered all the captives held here.
        held = [s for s in state["spies"] if hasattr(s, "holder")]
        assert {(s.owner, s.holder, s.name_index) for s in held} == (
            set() if i < 5 else {(1, 0, 5)} if i == 5 else {(1, 0, 5), (1, 0, 1)})
        assert sorted(state["trade_1"].our_captive_offers) == sorted(
            f"{s.name} (name index {s.name_index})" for s in held)
    assert [s["routes"].active_count for s in states] == [2, 2, 1, 1, 0, 0, 0, 0, 0, 1]
    assert [s["congress"].favor for s in states] == [114, 114, 160, 160, 163, 166, 169, 169, 173, 177]
    # The new wildcard changes the estimate, not the work already invested.
    orders = [s["production_196610"][0] for s in states[2:6]]
    assert [(o.production_progress, o.turns, o.cost) for o in orders] == [
        (229, 2, 262), (229, 1, 262), (260, 1, 262), (0, 11, 300)]
    assert any(getattr(s, "unit_id", None) == 2228237 for s in states[5]["spies"])
    escaping, transit, home, reassigned = [
        s for state in states[6:] for s in state["spies"] if s.name == "阿布巴卡尔"]
    assert escaping.unit_id == 2097161 and "DISTRICT_AERODROME" in escaping.escape_routes
    assert transit.unit_id is None and transit.return_turn == 247
    assert home.unit_id == reassigned.unit_id == 2293769
    assert home.city_owner == 0 and reassigned.current_mission == "COUNTERSPY"


def test_hong_kong_governor_spies_and_congress():
    selected = readers(CITIES, [2], routes=True, governors=True)
    points = json.loads(INDONESIA.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in INDONESIA_POINTS]
    assert all(p["world"] == ["CIVILIZATION_INDONESIA", 2064122368, 0] for p in points)
    assert [p["turn"] for p in points] == [198, 198, 198, 198, 200, 201, 201, 202, 202, 203,
                                          204, 204, 206, 209, 210, 210, 210, 210, 211, 211]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    for state in states:
        check_shared_facts(state)
        assert {(c.player_id, c.capital_city_id) for c in state["envoys"].city_states} == {(7, 65536), (9, 65536)}
        assert ("间谍协定", "捏造丑闻", "A") in {
            (v.name, v.chosen_thing, v.chosen_label) for v in state["congress"].resolutions
        }

    gov = [s["governors"] for s in states]
    assert [(g.points_available, g.points_spent) for g in gov[:2]] == [(1, 10), (0, 11)]
    amani = [next(g for g in status.appointed if g.governor_type == "GOVERNOR_THE_AMBASSADOR")
             for status in gov[1:]]
    assert (amani[0].assigned_city_owner, amani[0].assigned_city_id) == (None, -1)
    assert all((g.assigned_city_owner, g.assigned_city_id) == (7, 65536) for g in amani[1:])
    assert [g.turns_to_establish for g in amani[1:9]] == [5, 5, 3, 2, 2, 1, 1, 0]
    assert [s["routes"].active_count for s in states] == [1] * 2 + [2] * 11 + [3] * 7
    # Separate the effect of spending a token, establishing Amani and changing suzerain.
    hk = [next(c for c in s["envoys"].city_states if c.player_id == 7) for s in states]
    assert [(states[i]["envoys"].tokens_available, hk[i].effective_envoys, hk[i].suzerain_id)
            for i in (7, 8, 9, 13, 14, 18, 19)] == [
        (2, 2, 2), (1, 3, 2), (1, 5, 2), (1, 5, 2), (1, 5, 0), (1, 5, 0), (0, 6, 0)]

    quotes = [[o for o in s["production_196610"] if o.item_name == "UNIT_SPY"] for s in states]
    assert [(q.cost, q.turns, q.production_progress) for i in (2, 3, 4, 5, 16) for q in quotes[i]] == [
        (112, 9, 0), (112, 6, 0), (112, 4, 48), (150, 5, 66), (187, 11, 0)]
    assert not any(quotes[12:16])
    rosters = [{u.unit_id: u for u in s["spies"]} for s in states]
    assert rosters[5][1376257].name == rosters[6][None].name == rosters[10][1441793].name
    op = "FABRICATE_SCANDAL"
    assert rosters[13][1441793].current_mission == op
    assert all(op not in r[1638410].available_ops for r in rosters[13:16])
    assert rosters[14][1441793].is_escaping and rosters[14][1441793].xp == 15
    promoted = rosters[15][1441793]
    assert promoted.is_escaping and promoted.rank == 2 and promoted.moves == 0
    assert 1441793 not in rosters[16]
    assert rosters[16][1638410].mission_targets[op] == [[43, 12]]
    assert rosters[17][1638410].current_mission == op


def test_congress_transition_with_two_active_spies():
    selected = readers(CITIES, [2], routes=True, governors=True)
    points = json.loads(SESSION.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in SESSION_POINTS]
    assert [p["turn"] for p in points] == [213, 215, 216, 216, 217, 218]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    for s in states:
        check_shared_facts(s)
    assert [s["congress"].favor for s in states] == [105, 113, 117, 117, 121, 25]
    assert [len(s["spies"]) for s in states] == [1, 1, 2, 2, 2, 2]
    assert all({u.unit_id: u.current_mission for u in s["spies"]} ==
               {1769477: "COUNTERSPY", 1638410: "FABRICATE_SCANDAL"} for s in states[3:])
    before, after = states[-2:]
    assert ("雇佣兵公司", "生产力", "B") in {
        (v.name, v.chosen_thing, v.chosen_label) for v in after["congress"].resolutions}
    for city in CITIES:
        key = f"production_{city}"
        for state, medic in [(before, 185), (after, 93)]:
            assert {o.item_name: o.cost for o in state[key]} == {
                "UNIT_SETTLER": 40, "UNIT_BUILDER": 31, "UNIT_MEDIC": medic}


def test_first_contact_during_spy_return_and_third_spy_completion():
    selected = readers(CITIES, [2], routes=True, governors=True)
    points = json.loads(RETURN.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in RETURN_POINTS]
    assert [p["turn"] for p in points] == [219, 219, 220, 222, 223, 224, 225, 225]
    states = [{key: selected[key][1](rows) for key, rows in p["frames"].items()} for p in points]
    for s in states:
        check_shared_facts(s)
    assert [next(c.has_met for c in s["diplomacy"] if c.player_id == 1)
            for s in states] == [False] * 5 + [True] * 3
    assert states[1]["trade_2"].our_gpt - states[0]["trade_2"].our_gpt == 10
    assert states[1]["trade_2"].our_gold == states[0]["trade_2"].our_gold
    assert [[o.production_progress for o in s["production_65536"] if o.item_name == "UNIT_SPY"]
            for s in states[2:]] == [[0], [112], [156], [201], [], []]
    rosters = [{u.unit_id: u for u in s["spies"]} for s in states]
    assert rosters[2][1638410].current_mission == "FABRICATE_SCANDAL"
    assert rosters[3][1638410].status == "idle"
    assert rosters[4][None].return_turn == 224
    assert rosters[4][None].name == rosters[3][1638410].name == rosters[5][1835018].name
    assert rosters[5][1835018].rank == 2
    targets = rosters[6][1900546].mission_targets["COUNTERSPY"]
    assert [38, 7] not in targets and [36, 7] in targets
    assert {(u.x, u.y, u.current_mission) for u in rosters[7].values()} == {
        (36, 7, "COUNTERSPY"), (38, 7, "COUNTERSPY"), (37, 10, "COUNTERSPY")}


def test_flood_repairs_policy_income_and_request_aid():
    points = json.loads(FLOOD.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in FLOOD_POINTS]
    selected = readers(CITIES, [2], routes=True, governors=True)
    states = {}
    for point in points:
        assert point["world"] == ["CIVILIZATION_INDONESIA", 2064122368, 0]
        state = {key: selected[key][1](rows) for key, rows in point["frames"].items()}
        check_shared_facts(state)
        states[point["source"]] = state

    def envoys(key, player):
        status = states[key]["envoys"]
        return status.tokens_available, next(c.effective_envoys for c in status.city_states if c.player_id == player)

    def options(key, item, city=65536):
        return [o for o in states[key][f"production_{city}"] if o.item_name == item]

    assert [envoys(k, 7) for k in ("DW36", "DW69")] == [(4, 6), (3, 7)]
    assert [states[k]["routes"].active_count for k in ("DW36", "DW69", "DY277", "DY298")] == [2, 3, 1, 3]
    assert [options(k, "UNIT_MEDIC", 131073)[0].production_progress
            for k in ("DW36", "DW105", "DX200", "DX290")] == [62, 62, 62, 82]
    assert [sum(u.status == "idle" for u in states[k]["spies"]) for k in ("DX200", "DX250")] == [2, 0]
    assert [envoys(k, 9) for k in ("DX548", "DX564")] == [(3, 21), (2, 22)]
    before, sent = (states[k]["trade_2"] for k in ("DX548", "DX564"))
    assert sent.our_gold == before.our_gold and sent.our_gpt - before.our_gpt == 1
    assert sent.our_favor == before.our_favor == 101
    assert states["DY163"]["congress"].turns_until_next == 19
    assert [o.is_repair for o in options("DY298", "DISTRICT_HARBOR")] == [False, True]
    harbor, = options("DZ18", "DISTRICT_HARBOR")
    assert harbor.is_repair and (harbor.repair_x, harbor.repair_y) == (38, 6)
    assert not options("DZ77", "DISTRICT_HARBOR")
    assert options("DZ77", "BUILDING_LIGHTHOUSE")[0].production_progress == 35
    assert options("DZ199", "BUILDING_SHIPYARD")[0].production_progress == 86
    for key, met in (("DZ77", False), ("DZ199", True)):
        assert next(c.has_met for c in states[key]["diplomacy"] if c.player_id == 3) is met
        assert {u.return_turn for u in states[key]["spies"] if u.status == "in_transit"} == {243}
        for city in CITIES:
            assert bool(options(key, "PROJECT_SEND_AID", city)) is met
    arriving, = (u for u in states["EA248"]["spies"] if u.city_owner == 9)
    assert arriving.unit_id == 2031626 and arriving.status == "idle"
    assert [envoys(k, 9) for k in ("EA265", "EA307")] == [(5, 22), (4, 23)]
    before, sent = (states[k]["trade_2"] for k in ("EA265", "EA307"))
    assert sent.our_gold == before.our_gold and sent.our_gpt - before.our_gpt == 1
    assert [envoys(k, 8) for k in ("EC16", "EC57")] == [(3, 0), (2, 1)]
    assert [states[k]["trade_2"].is_at_war for k in ("EB167", "EC16")] == [False, True]
    assert [options(k, "PROJECT_SEND_AID", 131073)[0].production_progress
            for k in ("EB63", "EB135", "EB167", "EC16", "EC244", "EC313", "EC418")] == [15, 30, 45, 60, 75, 91, 0]
    escaping, = (u for u in states["EC313"]["spies"] if u.is_escaping)
    assert escaping.unit_id == arriving.unit_id and escaping.xp == 45
    assert all(u.unit_id != escaping.unit_id for u in states["EC339"]["spies"])
    assert states["EC339"]["trade_2"].our_gold - states["EC354"]["trade_2"].our_gold == 200
    for key, total, active, capacity in (("EC339", 2, 2, 3), ("EC354", 3, 2, 3),
                                         ("EC418", 1, 0, 2), ("EC442", 1, 1, 2)):
        routes = states[key]["routes"]
        assert (len(routes.traders), routes.active_count, routes.capacity) == (total, active, capacity)
        for city in CITIES:
            trader, = options(key, "UNIT_TRADER", city)
            assert trader.can_produce is (key != "EC354")
    blocked, = options("EC313", "DISTRICT_HARBOR")
    assert blocked.is_repair and not blocked.can_produce and (blocked.repair_x, blocked.repair_y) == (38, 6)


def test_mali_orders_are_independent_of_prices_and_keep_progress_after_occupation():
    selected = readers(CITIES, routes=True, governors=True, queues=True)
    points = json.loads(MALI.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in MALI_POINTS]
    states = {}
    for point in points:
        assert point["world"] == ["CIVILIZATION_MALI", -1000779520, 0]
        state = {key: selected[key][1](rows) for key, rows in point["frames"].items()}
        check_shared_facts(state)
        source = point["source"]
        if source.startswith("EC"):
            states[int(source[2:])] = state
        else:
            states[source] = state
    assert [states[k]["queues"][65536] for k in (587, 597, 607, 663)] == [
        ("UNIT_SPY", 10), ("PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 2), ("UNIT_SPY", 10), ("UNIT_SPY", 9)]

    def order(n, city, name):
        item, = (o for o in states[n][f"production_{city}"] if o.item_name == name)
        return item.can_produce, item.production_progress, item.turns

    assert [order(n, 65536, "UNIT_SPY") for n in (587, 597, 607)] == [(True, 0, 10)] * 3
    assert [order(n, 65536, "UNIT_SPY")[1] for n in (663, 720, 788, 813)] == [12, 24, 36, 48]
    assert [states[k]["envoys"].tokens_available for k in (720, 747, 813)] == [12, 9, 11]
    assert states[720]["envoys"].city_states[0].effective_envoys == 3
    assert states[747]["envoys"].city_states[0].effective_envoys == 6
    assert not states[1018]["spies"]
    assert order(1018, 65536, "UNIT_SPY") == (True, 108, 1)
    assert [next(o.cost for o in states[1057][f"production_{city}"] if o.item_name == "UNIT_SPY")
            for city in CITIES] == [150, 150, 150]
    assert states[1057]["spies"][0].unit_id == 1179657
    assert states[1084]["queues"][65536] == ("PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 1)
    assert order(1119, 65536, "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB") == (False, 92, None)
    assert [states[k]["congress"].turns_until_next for k in (1119, 1171, 1235)] == [1, 0, 19]
    for k in (1084, 1119, 1171):
        spy, = states[k]["spies"]
        assert spy.unit_id is None and spy.return_turn == 178 and spy.city_owner == 4
    arrived, = states[1235]["spies"]
    assert arrived.unit_id == 1245193 and arrived.name == spy.name and arrived.city_owner == 4
    assert not any(c.has_met for c in states[1235]["diplomacy"])
    assert states[1235]["envoys"].city_states[0].suzerain_id == 0
    assert order(1235, 196610, "BUILDING_STOCK_EXCHANGE") == (False, 34, None)
    assert states[1235]["queues"][131073] == ("BUILDING_STOCK_EXCHANGE", 14)
    assert states[1254]["queues"][196610] == ("PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 23)
    assert states[813]["queues"][196610][0] == "QUEUE_CURRENT_ITEM_UNKNOWN"
    assert states[829]["queues"][196610][0] == "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB"
    assert [order(n, 196610, "BUILDING_STOCK_EXCHANGE") for n in (788, 813, 829, 858, 872, 913)] == [
        (True, 10, 44), (False, 10, None), (False, 10, None), (True, 10, 44), (True, 10, 44), (True, 13, 34)]


    # Same-turn interventions isolate travel, counterspy, queue swap and envoy spend.
    a, b, c, d, e, f = [states[k] for k in ("ED10", "ED22", "ED72", "ED87", "ED101", "ED111")]
    assert [v["spies"][0].unit_id for v in (a,b,c)] == [1245193, None, 1310729]
    assert [20, 24] in a["spies"][0].mission_targets["TRAVEL"]
    assert b["spies"][0].return_turn == 179
    assert [19, 25] in c["spies"][0].mission_targets["COUNTERSPY"]
    assert d["spies"][0].current_mission == "COUNTERSPY"
    assert order("ED87", 196610, "BUILDING_STOCK_EXCHANGE") == (True, 34, 31)
    assert e["queues"][196610] == ("BUILDING_STOCK_EXCHANGE", 31)
    assert [(v["envoys"].tokens_available, v["envoys"].city_states[0].effective_envoys)
            for v in (e, f)] == [(11, 6), (10, 7)]
    for before, after, changed in ((a,b,"spies"), (c,d,"spies"), (d,e,"queues"), (e,f,"envoys")):
        assert {k for k in before if before[k] != after[k]} == {changed}

    before, after, next_turn = (states[k] for k in ("EE154", "EE170", "EE217"))
    assert {k for k in before if before[k] != after[k]} == {"envoys"}
    assert [v["envoys"].tokens_available for v in (before, after, next_turn)] == [12, 11, 11]
    geneva = [next(c for c in v["envoys"].city_states if c.player_id == 9)
              for v in (before, after, next_turn)]
    assert [(v.effective_envoys, v.suzerain_id) for v in geneva] == [(2, -1), (3, 0), (3, 0)]
    assert [v["congress"].favor for v in (states["EE116"], before, after, next_turn)] == [47, 50, 50, 54]


def mali_states(path, sources, partners=()):
    selected = readers(CITIES, partners, routes=True, governors=True, queues=True)
    points = json.loads(path.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in sources]
    states = {}
    for p in points:
        assert p["world"] == ["CIVILIZATION_MALI", -1000779520, 0]
        assert selected.keys() == p["frames"].keys()
        state = {k: selected[k][1](rows) for k, rows in p["frames"].items()}
        check_shared_facts(state)
        states[p["source"]] = state
    return states


def test_mali_repair_progress_survives_blockers_and_envoy_spending():
    states = mali_states(REPAIRS, REPAIR_POINTS)
    assert [states[k]["queues"][196610] for k in ("EE283", "EE293")] == [
        ("nothing", 0), ("PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 22)]
    assert [states[k]["spies"][0].mission_end_turn for k in ("EF18", "EF140", "EF242")] == [187, 187, None]
    assert states["EF269"]["spies"][0].return_turn == 189
    assert {spy.unit_id for spy in states["EF341"]["spies"]} == {None, 1441801}

    def bank(key):
        item, = (v for v in states[key]["production_65536"] if v.item_name == "BUILDING_BANK")
        return item.can_produce, item.production_progress

    assert states["EG47"]["queues"][65536] == ("BUILDING_MARKET", 1)
    assert [bank(k) for k in ("EG10", "EG47", "EG121", "EG144", "EG184", "EG216", "EG260", "EG336")] == [
        (False, 86), (False, 86), (True, 86), (True, 86), (True, 103), (True, 103), (False, 103), (False, 103)]
    before, after = (states[k] for k in ("EG184", "EG216"))
    assert {k for k in before if before[k] != after[k]} == {"envoys"}
    for state, tokens, strength in ((before, 13, 3), (after, 10, 6)):
        assert state["envoys"].tokens_available == tokens
        geneva, = (c for c in state["envoys"].city_states if c.player_id == 9)
        assert (geneva.effective_envoys, geneva.suzerain_id) == (strength, 0)
        assert {s.mission_end_turn for s in state["spies"]} == {196, 198}


def test_maya_access_and_relationship_change_independently_during_congress_and_travel():
    states = mali_states(MAYA, MAYA_POINTS, [2])
    maya = {k: next(c for c in v["diplomacy"] if c.player_id == 2) for k, v in states.items()}
    assert [(maya[k].has_embassy, maya[k].they_have_embassy, maya[k].relationship_score, maya[k].access_level)
            for k in ("EG464", "EG488", "EH39", "EH78", "EH172", "EH435", "EH466", "EH661", "EH671")] == [
        (False, False, -4, 1), (True, False, 1, 2), (True, False, 1, 2), (True, False, 4, 2),
        (True, True, 6, 2), (True, True, 6, 2), (True, True, 14, 2), (True, True, 14, 2), (True, True, 14, 3)]
    assert not maya["EG464"].visible_cities
    assert (37, 8) in [(c.x, c.y) for c in maya["EG488"].visible_cities]
    assert [states[k]["congress"].favor for k in ("EH326", "EH435", "EH624", "EH661")] == [114, 50, 50, 54]
    for k in ("EH284", "EH326", "EH435", "EH466", "EH514", "EH624"):
        traveler, = (s for s in states[k]["spies"] if s.unit_id is None)
        assert (traveler.return_turn, traveler.mission_end_turn) == (199, None)
    before, after = ({s.unit_id: s for s in states[k]["spies"]} for k in ("EH661", "EH671"))
    assert before[1572864] == after[1572864]
    assert before[1638409].mission_targets["LISTENING_POST"] == [[37, 8]]
    spy = after[1638409]
    assert (spy.current_mission, spy.city_owner, spy.mission_end_turn) == ("LISTENING_POST", 2, 203)


def test_reload_and_amanis_arrival_when_listening_post_ends():
    states = mali_states(MAYA, MAYA_POINTS, [2])
    assert states["EH671"] == states["EI184"]
    observed = []
    for key in ("EI184", "EI206", "EI237", "EI265", "EI300", "EI353"):
        state = states[key]
        amani, = (g for g in state["governors"].appointed if g.assigned_city_owner == 9)
        geneva, = (c for c in state["envoys"].city_states if c.player_id == 9)
        maya, = (c for c in state["diplomacy"] if c.player_id == 2)
        assert amani.assigned_city_id == geneva.capital_city_id
        observed.append((amani.turns_to_establish, amani.is_established, state["envoys"].tokens_available,
                         geneva.effective_envoys, maya.access_level))
    assert observed == [
        (4, False, 10, 6, 3), (3, False, 10, 6, 3), (2, False, 12, 6, 3),
        (2, False, 11, 7, 3), (1, False, 11, 7, 3), (0, True, 11, 9, 2)]
    assert {s.unit_id: s.current_mission for s in states["EI353"]["spies"]} == {
        1572864: "COUNTERSPY", 1638409: "none"}


def test_merchant_route_capacity_and_owls_envoys_survive_distinct_transitions():
    states = mali_states(BENTZ, BENTZ_POINTS, [2])
    before, after = states["EM124"], states["EM169"]
    assert {k for k in before if before[k] != after[k]} == {"routes"}
    assert [(s["routes"].capacity, s["routes"].active_count) for s in (before, after)] == [(3, 1), (4, 1)]
    assert before["routes"].traders == after["routes"].traders
    # Buying the queued building affects only this city's order.
    bought, trained = states["EM242"], states["EM464"]
    assert states["EM219"]["queues"][131073] == ("BUILDING_SEWER", 8)
    assert bought["queues"][131073] == ("nothing", 0)
    assert bought["queues"][65536] == states["EM219"]["queues"][65536] == ("BUILDING_SEWER", 4)
    assert states["EM219"]["trade_2"].our_gold - bought["trade_2"].our_gold == 320
    assert states["EM426"]["queues"][65536] == ("BUILDING_SEWER", 1)
    assert trained["queues"][65536] == ("nothing", 0)

    observations = []
    for key in ("EM317", "EM332", "EM345", "EM426", "EM464"):
        state = states[key]
        tokens = state["envoys"].tokens_available
        strengths = {c.player_id: c.effective_envoys for c in state["envoys"].city_states}
        observations.append((state["routes"].active_count, tokens, strengths[4], strengths[9]))
    assert observations == [(0, 11, 7, 9), (1, 11, 7, 10), (2, 11, 8, 10), (2, 11, 8, 10), (1, 13, 8, 10)]
    assert {t.unit_id for t in trained["routes"].traders} == {1769476}


def test_embassy_refusal_spy_escape_pledge_and_congress_policy():
    states = mali_states(PLEDGE, PLEDGE_POINTS, [1, 2])
    assert states["EM560"] == states["EM575"]
    assert states["EM644"]["queues"][65536] == ("QUEUE_CURRENT_ITEM_UNKNOWN", -1)
    transit, escape, removed = (states[k]["spies"] for k in ("EM662", "EM725", "EM744"))
    assert {s.return_turn or s.mission_end_turn for s in transit} == {215}
    spy, = (s for s in escape if s.unit_id == 1638409)
    assert spy.is_escaping and spy.escape_routes == ["DISTRICT_CITY_CENTER"]
    assert [s.unit_id for s in removed] == [1835008]
    assert [next(c for c in states[k]["diplomacy"] if c.player_id == 1).diplomatic_state
            for k in ("EM644", "EM725")] == ["UNFRIENDLY", "DENOUNCED"]
    for key, favor in (("EM755", 118), ("EM803", 148), ("EN109", 156), ("EN198", 10)):
        state = states[key]
        assert state["congress"].favor == state["trade_1"].our_favor == state["trade_2"].our_favor == favor
    for key, turns in (("EN198", 12), ("EN224", 8)):
        state = states[key]
        quote, = (q for q in state["production_65536"] if q.item_name == "UNIT_SPY")
        assert (quote.turns, quote.production_progress, quote.cost) == (turns, 22, 187)
        assert state["queues"][65536] == ("UNIT_SPY", turns)
        assert state["spies"][0].mission_end_turn == 223


def test_three_partners_and_transfer_of_envoy_influence():
    states = mali_states(SPAIN, SPAIN_POINTS, [1, 2, 3])
    assert states["EN372"] == states["EN385"]  # Spain refused our embassy.
    assert [next(c.diplomatic_state for c in states[k]["diplomacy"] if c.player_id == 2)
            for k in ("EN334", "EN349", "EN372")] == ["FRIENDLY", "DECLARED_FRIEND", "ALLIED"]
    assert states["EN372"]["trade_2"].current_alliance == "RESEARCH"
    observed = []
    for key in ("EN463", "EN486", "EN496", "EN517", "EN532"):
        state = states[key]
        geneva = next(c for c in state["envoys"].city_states if c.player_id == 9)
        observed.append((state["envoys"].tokens_available, geneva.effective_envoys, geneva.suzerain_id,
                         state["trade_3"].our_gpt - states["EN463"]["trade_3"].our_gpt))
    assert observed == [(13, 10, 0, 0), (13, 10, 0, 18), (12, 11, 0, 19), (12, 9, -1, 17), (11, 10, 0, 18)]
    assert not states["EN532"]["trade_3"].has_open_borders and states["EN642"]["trade_3"].has_open_borders
    assert [states[k]["congress"].favor for k in ("EN532", "EN642", "EO60", "EO139")] == [19, 5, 10, 15]


def test_simultaneous_spy_arrival_recruitment_and_district_repairs():
    states = mali_states(SPAIN, SPAIN_POINTS, [1, 2, 3])
    brussels = []
    for key in ("EO158", "EO210", "EO282", "EO320"):
        envoys = states[key]["envoys"]
        brussels.append((envoys.tokens_available, next(c.effective_envoys for c in envoys.city_states if c.player_id == 4)))
    assert brussels == [(13, 8), (12, 9), (12, 9), (12, 11)]
    spy, = states["EO139"]["spies"]
    travelling, = states["EO158"]["spies"]
    arrived = {s.unit_id: s for s in states["EO320"]["spies"]}
    assert spy.unit_id == 1835008 and travelling.unit_id is None and travelling.return_turn == 225
    assert spy.name == travelling.name == arrived[1966080].name != arrived[2031628].name
    assert {s.unit_id: (s.city_owner, s.current_mission, s.mission_end_turn) for s in states["EO366"]["spies"]} == {
        1966080: (9, "FABRICATE_SCANDAL", 231), 2031628: (0, "COUNTERSPY", 233)}
    for city in (65536, 196610):
        assert states["EO366"]["queues"][city] == ("DISTRICT_SUGUBA", 1)
        assert states["EO388"]["queues"][city] == ("nothing", 0)
        options = {q.item_name: q for q in states["EO388"][f"production_{city}"]}
        assert options["BUILDING_MARKET"].can_produce == (city == 65536)
        if city == 196610:
            assert options["DISTRICT_SUGUBA"].is_repair and options["DISTRICT_SUGUBA"].production_progress == 22
        else:
            assert "DISTRICT_SUGUBA" not in options


def test_harbor_escape_promotion_and_same_turn_interruption():
    states = mali_states(SPAIN, SPAIN_POINTS, [1, 2, 3])
    def agent(key):
        return next(s for s in states[key]["spies"] if s.name == "莫科塔尔")

    assert agent("EP229").escape_routes == ["DISTRICT_HARBOR", "DISTRICT_CITY_CENTER"]
    assert agent("EP262").return_turn == 233 and agent("EP262").unit_id is None
    assert agent("EP336").unit_id == 2097152 and agent("EP336").xp == 15
    promoted = agent("EP374")
    assert promoted.rank == 2 and promoted.moves == 0 and "COUNTERSPY" in promoted.available_ops
    assert agent("EP386").mission_end_turn == agent("EP458").mission_end_turn == 241
    assert agent("EP529").status == "idle" and agent("EP529").mission_end_turn is None
    assert agent("EP542").mission_end_turn == 242
    assert [(agent(k).x, agent(k).y) for k in ("EP458", "EP529", "EP542")] == [(21, 30), (22, 28), (22, 28)]


def test_congress_aid_alliance_expiry_and_commerce():
    states = mali_states(SPAIN, SPAIN_POINTS, [1, 2, 3])
    assert [states[k]["congress"].favor for k in ("EP569", "EP679", "EP735", "EP815")] == [75, 68, 73, 50]
    for city, duration in ((65536, 4), (131073, 8)):
        assert states["EP735"]["queues"][city] == ("nothing", 0)
        assert states["EP752"]["queues"][city] == ("PROJECT_SEND_AID", duration)
        assert states["EP815"]["queues"][city] == ("PROJECT_SEND_AID", duration - 1)
    spanish = [next(c for c in states[k]["diplomacy"] if c.player_id == 3) for k in ("EP168", "EP229")]
    assert [c.they_have_embassy for c in spanish] == [False, True]
    assert not any(c.has_embassy for c in spanish)
    maya = [states[k]["trade_2"] for k in ("EP973", "EP1015", "EP1038", "EP1068")]
    assert [(d.current_alliance, d.alliance_eligible) for d in maya] == [
        ("RESEARCH", False), (None, False), (None, True), ("ECONOMIC", False)]
    before, after = states["EP1115"], states["EP1130"]
    assert before["trade_1"].our_gold == after["trade_1"].our_gold
    def faith(state):
        balances = {q.balance for o in state["production_65536"] for q in o.purchases if q.currency == "YIELD_FAITH"}
        balance, = balances
        return balance
    assert faith(before) - faith(after) == 260
    assert all(o.item_name != "BUILDING_STOCK_EXCHANGE" for o in after["production_65536"])
    for key, active, envoys in (("EP1172", 3, 10), ("EP1193", 4, 11)):
        state = states[key]
        assert len(state["routes"].traders) == state["routes"].capacity == 4
        assert state["routes"].active_count == active and state["envoys"].tokens_available == 14
        assert next(c.effective_envoys for c in state["envoys"].city_states if c.player_id == 9) == envoys
        quote, = (q for q in state["production_196610"] if q.item_name == "UNIT_TRADER")
        assert not quote.can_produce and not any(q.can_purchase for q in quote.purchases)


def test_final_trade_replacement_and_mission_beyond_terminal_turn():
    states = mali_states(SPAIN, SPAIN_POINTS, [1, 2, 3])
    before, lost, bought, started = (states[k] for k in ("EP1470", "EP1573", "EP1594", "EP1615"))

    def traders(state):
        return {t.unit_id for t in state["routes"].traders}

    assert traders(before) - traders(lost) == {2359306}
    assert traders(bought) - traders(lost) == {2490378}
    assert 2359306 % 65536 == 2490378 % 65536
    assert lost["trade_1"].our_gold - bought["trade_1"].our_gold == 225
    assert [s["routes"].active_count for s in (lost, bought, started)] == [1, 1, 3]
    final = mali_states(FINAL_MALI, FINAL_POINTS, [1, 2, 3])["ES15"]
    assert json.loads(FINAL_MALI.read_text(encoding="utf-8"))[0]["turn"] == 251
    assert not started["envoys"].game_over and final["envoys"].game_over
    assert started["envoys"].tokens_available == final["envoys"].tokens_available == 15
    assert {c.player_id: (c.effective_envoys, c.can_send_envoy)
            for c in final["envoys"].city_states} == {4: (13, False), 9: (13, False)}
    assert final["trade_2"].current_alliance == "ECONOMIC"
    assert final["queues"][65536] == final["queues"][196610] == ("QUEUE_CURRENT_ITEM_UNKNOWN", -1)
    agent, = final["spies"]
    assert agent.unit_id == 2424832 and agent.mission_end_turn == 253


def test_new_ballot_branch_and_arriving_spy():
    states = mali_states(BALLOT_MALI, BALLOT_POINTS, [1, 2, 3])
    before, arrived, assigned = states.values()
    assert [s["congress"].favor for s in states.values()] == [73, 54, 54]
    assert [s["queues"][131073] for s in states.values()] == [("PROJECT_SEND_AID", n) for n in (8, 7, 7)]
    travel, = [s for s in before["spies"] if s.status == "in_transit"]
    assert travel.unit_id is None and travel.return_turn == 238
    idle, active = [next(s for s in state["spies"] if s.unit_id == 2293766) for state in (arrived, assigned)]
    assert travel.name == idle.name == active.name
    assert idle.status == "idle" and "FABRICATE_SCANDAL" in idle.available_ops
    assert active.status == "on_mission" and not active.available_ops
    assert (active.current_mission, active.city_owner, active.x, active.y, active.mission_end_turn) == (
        "FABRICATE_SCANDAL", 9, 16, 19, 246)
    assert arrived["envoys"] == assigned["envoys"]  # Assignment is not completion.


def test_changed_envoy_and_production_survive_score_boundary():
    states = mali_states(BRANCH_MALI, BRANCH_POINTS, [1, 2, 3])
    before, changed, final = states.values()
    assert [s["envoys"].tokens_available for s in states.values()] == [15, 14, 14]
    assert [s["envoys"].game_over for s in states.values()] == [False, False, True]
    assert [next(c.effective_envoys for c in s["envoys"].city_states if c.player_id == 9)
            for s in states.values()] == [13, 14, 14]
    assert before["queues"][131073] == ("PROJECT_SEND_AID", 5)
    project = "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB"
    assert [s["queues"][131073] for s in (changed, final)] == [(project, 13), (project, 12)]
    assert changed["trade_2"].our_gold == before["trade_2"].our_gold
    assert changed["trade_2"].our_favor == before["trade_2"].our_favor
    assert not any(c.can_send_envoy for c in final["envoys"].city_states)


def test_geneva_two_spies_one_plot_and_owner_scoped_governor():
    states = mali_states(GENEVA, GENEVA_POINTS, [1, 2, 3])
    def roster(k):
        return {s.unit_id: s for s in states[k]["spies"]}

    for key, owner, counts in [("EW50", 4, (12, 10)), ("EW73", 9, (10, 10)), ("EW383", 9, (10, 12))]:
        state = states[key]
        amani, = [g for g in state["governors"].appointed if g.governor_type == "GOVERNOR_THE_AMBASSADOR"]
        assert (amani.assigned_city_owner, amani.assigned_city_id) == (owner, 65536)
        assert {c.player_id: c.effective_envoys for c in state["envoys"].city_states} == dict(zip([4, 9], counts))
        assert state["envoys"].tokens_available == 14
    assert roster("EW314")[None].return_turn == 244
    assert roster("EW431")[2359296].name == roster("EW314")[None].name
    pair = roster("EW510")
    assert set(pair) == {2359296, 2293766}
    assert {(s.city_owner, s.x, s.y) for s in pair.values()} == {(9, 16, 19)}
    assert pair[2293766].mission_end_turn == 246 and pair[2293766].current_mission == "FABRICATE_SCANDAL"
    assert "FABRICATE_SCANDAL" not in pair[2359296].available_ops
    assert set(roster("EW595")) == {2359296}
    assert "FABRICATE_SCANDAL" in roster("EW595")[2359296].available_ops
    assert states["EW510"]["trade_2"].current_alliance is None
    assert states["EW595"]["trade_2"].current_alliance == "RESEARCH"
    for k in ("EX30", "EX211"):
        assert roster(k)[2359296].mission_end_turn == 254
    assert states["EX211"]["envoys"].game_over
    assert states["EX136"]["queues"][196610] == ("DISTRICT_SUGUBA", 1)
    assert states["EX188"]["queues"][196610] == ("BUILDING_MARKET", 1)


def test_two_trade_bonuses_and_one_manual_envoy_while_aid_is_suspended():
    states = mali_states(TWO_ROUTES, TWO_ROUTE_POINTS, [1, 2, 3])
    for key, routes, tokens, brussels, geneva in (
            ("EY35", 1, 16, 10, 12), ("EY58", 1, 16, 10, 12), ("EY69", 2, 16, 10, 13),
            ("EY80", 2, 15, 11, 13), ("EZ67", 3, 15, 12, 13), ("EZ110", 3, 15, 12, 13)):
        state = states[key]
        envoys = state["envoys"]
        assert state["routes"].active_count == routes and envoys.tokens_available == tokens
        assert {(c.player_id, c.capital_city_id): c.effective_envoys for c in envoys.city_states} == {
            (4, 65536): brussels, (9, 65536): geneva}
    for key, state in states.items():
        spy, = state["spies"]
        assert (spy.city_owner, spy.unit_id) == (9, 2359296)
        assert spy.mission_end_turn == (None if key == "EY35" else 254)
        assert state["trade_2"].current_alliance == "RESEARCH"
        assert not next(c for c in state["diplomacy"] if c.player_id == 3).has_embassy
        orders = {o.item_name: o for o in state["production_196610"]}
        assert orders["PROJECT_SEND_AID"].production_progress == 67
        repaired = key in {"EZ96", "EZ110"}
        assert orders["BUILDING_MARKET"].can_produce is repaired
        assert state["congress"].favor == (93 if repaired else 88)
    assert states["EZ10"]["queues"][196610] == ("PROJECT_SEND_AID", 3)
    assert states["EZ30"]["queues"][196610] == ("DISTRICT_SUGUBA", 1)
    assert states["EZ96"]["queues"][196610] == ("nothing", 0)
    assert states["EZ110"]["queues"][196610] == ("PROJECT_SEND_AID", 2)


def test_voting_with_split_city_orders_and_envoy_spent():
    states = mali_states(VOTING, VOTING_POINTS, [1, 2, 3])
    assert [v["envoys"].tokens_available for v in states.values()] == [14, 14, 13, 13]
    assert [v["congress"].favor for v in states.values()] == [73, 73, 73, 74]
    before, after = states["EZ210"], states["EZ280"]
    for city, item, turns in ((65536, "PROJECT_SEND_AID", 4),
                              (131073, "PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 10)):
        assert before["queues"][city] == (item, turns)
        assert after["queues"][city] == (item, turns - 1)
    spy = next(s for s in after["spies"] if s.unit_id == 2293766)
    assert spy.status == "idle" and spy.city_owner == 9
    assert next(c for c in after["envoys"].city_states if c.player_id == 9).effective_envoys == 11


def test_same_budget_does_not_prove_same_favor_debit_or_ballot():
    from civ_api import lua

    before, after = mali_states(REVERSE, REVERSE_POINTS, [1, 2, 3]).values()
    assert before["envoys"] == after["envoys"]
    assert after["queues"][65536] == ("PROJECT_ENHANCE_DISTRICT_COMMERCIAL_HUB", 4)
    assert after["queues"][131073] == ("PROJECT_SEND_AID", 7)
    assert before["congress"].favor == 73
    for path, balance, counts in [(REVERSE, 10, [2, 1, 4, 5]), (VOTING, 74, [1, 2, 6, 2])]:
        lines = json.loads(path.read_text(encoding="utf-8"))[-1]["frames"]["congress"]
        token, = {l.split("|")[1] for l in lines if l.startswith("WC_BALLOT|")}
        report = lua.parse_world_congress_response(lines, vote_tokens={token})
        assert report.favor == balance
        assert [v.observed[1] for v in report.vote_review if v.status == "RECORDED"] == counts
        assert [f.status for f in report.review_facts if f.kind == "target"] == ["MATCH"] * 3
        debit, = [f for f in report.review_facts if f.kind == "debit"]
        assert debit.status == "UNKNOWN" and debit.data["planned"] == 68


def replay_spy_notice(index):
    from civ_api import GameState, lua
    states = mali_states(GENEVA, GENEVA_POINTS, [1, 2, 3])

    def snapshot(key, turn):
        units = {s.unit_id: lua.UnitInfo(s.unit_id, s.unit_index, s.name, "UNIT_SPY", s.x, s.y, 0, 1, 100, 100)
                 for s in states[key]["spies"]}
        return lua.TurnSnapshot(turn, units, {}, "", "")

    path = Path(".scratch/civ6/AdvancedSeven-20261212-EW/debug.jsonl")
    raw = next(b for b in path.read_bytes().splitlines() if json.loads(b)["sequence"] == 605)
    assert sha256(raw).hexdigest() == index["EW", 605]
    text = json.loads(raw)["result"]["content"][0]["text"]
    scope, frames = unpack(text, {"notifications": None})
    assert scope == (("CIVILIZATION_MALI", -1000779520, 0), 246)
    notices = lua.parse_notifications_response(frames["notifications"])
    event, = GameState._diff_snapshots(snapshot("EW510", 245), snapshot("EW595", 246), notices)
    assert "id:2293766" in event.message and "id:2359296" not in event.message
    assert "NOTIFICATION_SPY_KILLED" in event.message and "unit ID unverified" in event.message
    print(event.message)


def test_wonder_resume_preserves_envoys_counterspy_and_congress():
    selected = readers(EGYPT_CITIES, [1, 2, 3], routes=True, governors=True, queues=True)
    points = json.loads(EIFFEL.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in EIFFEL_POINTS]
    stock, queues, suzerains = [], [], []
    for p in points:
        assert p["turn"] == 213 and p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0]
        state = {k: selected[k][1](v) for k, v in p["frames"].items()}
        stock.append(state["envoys"].tokens_available)
        kumasi, = state["envoys"].city_states
        assert kumasi.player_id == 4 and kumasi.capital_city_id == 65536
        assert stock[-1] + kumasi.effective_envoys == 26
        suzerains.append(kumasi.suzerain_id)
        queues.append(state["queues"][131073])
        assert not next(c for c in state["diplomacy"] if c.player_id == 3).has_embassy
        spy, = state["spies"]
        assert (spy.unit_id, spy.current_mission, spy.mission_end_turn) == (1572875, "COUNTERSPY", 221)
        assert (state["congress"].favor, state["congress"].turns_until_next) == (88, 9)
        orders = {o.item_name: o for o in state["production_131073"]}
        assert orders["DISTRICT_GOVERNMENT"].can_produce is True
        assert orders["DISTRICT_COMMERCIAL_HUB"].can_produce is False
    assert stock == [23, 23, 22, 20, 18, 18] + [17] * 6
    assert suzerains == [1] * 4 + [-1] * 2 + [0] * 6
    recruit, tower = ("UNIT_SPY", 17), ("BUILDING_EIFFEL_TOWER", 63)
    assert queues == [("nothing", 0)] + [recruit] * 4 + [tower] * 2 + [recruit] * 2 + [tower] * 2 + [("DISTRICT_GOVERNMENT", 1)]


def test_egypt_repair_then_resume_after_reload_and_turn_change():
    selected = readers(EGYPT_CITIES, [1, 2, 3], routes=True, governors=True, queues=True)
    points = json.loads(RELOAD_EGYPT.read_text(encoding="utf-8"))
    assert [p["source"] for p in points] == [f"{s}{n}" for s, n in RELOAD_POINTS]
    assert [p["turn"] for p in points] == [213, 214, 214, 214]
    orders = []
    for p in points:
        assert p["world"] == ["CIVILIZATION_EGYPT", 54122368, 0]
        state = {k: selected[k][1](v) for k, v in p["frames"].items()}
        orders.append(state["queues"][131073])
        completed = p["turn"] == 214
        options = {o.item_name: o for o in state["production_131073"]}
        assert options["BUILDING_GOV_TALL"].can_produce is completed
        assert options["DISTRICT_COMMERCIAL_HUB"].can_produce is completed
        assert options["BUILDING_EIFFEL_TOWER"].turns == (62 if completed else 63)
        spy, = state["spies"]
        assert (spy.unit_id, spy.current_mission, spy.mission_end_turn) == (1572875, "COUNTERSPY", 221)
        cs, = state["envoys"].city_states
        assert (cs.suzerain_id, cs.effective_envoys, state["envoys"].tokens_available) == (0, 9, 17)
        congress = state["congress"]
        assert (congress.favor, congress.turns_until_next) == ((92, 8) if completed else (88, 9))
        assert all(state[f"trade_{i}"].our_favor == congress.favor for i in (1, 2, 3))
    assert orders == [("DISTRICT_GOVERNMENT", 1), ("nothing", 0), ("DISTRICT_COMMERCIAL_HUB", 1),
                      ("BUILDING_EIFFEL_TOWER", 62)]


if __name__ == "__main__":
    index = {(r['session'], r['sequence']): r["raw_line_sha256"]
             for r in map(json.loads, SAMPLE.with_name("live-receipts.jsonl").read_text(encoding="utf-8").splitlines())}
    total = 0
    for path, points in ((SERIES, project(index)), (OVERLAP, project(index, LATE_POINTS, "UNIT_SPY")),
                         (INDONESIA, project(index, INDONESIA_POINTS, SESSION_ITEMS, CITIES, [2], routes=True, governors=True)),
                         (SESSION, project(index, SESSION_POINTS, SESSION_ITEMS, CITIES, [2], routes=True, governors=True)),
                         (BENTZ, project(index, BENTZ_POINTS, LATE_MALI_ITEMS, CITIES, [2], routes=True, governors=True, queues=True)),
                         (REVERSE, project(index, REVERSE_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (VOTING, project(index, VOTING_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (TWO_ROUTES, project(index, TWO_ROUTE_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (RELOAD_EGYPT, project(index, RELOAD_POINTS, (*EIFFEL_ITEMS, "BUILDING_GOV_TALL"), EGYPT_CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (EIFFEL, project(index, EIFFEL_POINTS, EIFFEL_ITEMS, EGYPT_CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (GENEVA, project(index, GENEVA_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (BALLOT_MALI, project(index, BALLOT_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (BRANCH_MALI, project(index, BRANCH_POINTS, BRANCH_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (FINAL_MALI, project(index, FINAL_POINTS, SPAIN_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (SPAIN, project(index, SPAIN_POINTS, SPAIN_ITEMS, CITIES, [1, 2, 3], routes=True, governors=True, queues=True)),
                         (PLEDGE, project(index, PLEDGE_POINTS, LATE_MALI_ITEMS, CITIES, [1, 2], routes=True, governors=True, queues=True)),
                         (REPAIRS, project(index, REPAIR_POINTS, REPAIR_ITEMS, routes=True, governors=True, queues=True)),
                         (MAYA, project(index, MAYA_POINTS, REPAIR_ITEMS, CITIES, [2], routes=True, governors=True, queues=True)),
                         (MALI, project(index, MALI_POINTS, MALI_ITEMS, routes=True, governors=True, queues=True)),
                         (FLOOD, project(index, FLOOD_POINTS, FLOOD_ITEMS, CITIES, [2], routes=True, governors=True)),
                         (RETURN, project(index, RETURN_POINTS, SESSION_ITEMS, CITIES, [2], routes=True, governors=True)),
                         (MISSIONS, project(index, MISSION_POINTS, "UNIT_SPY")),
                         (INTEL, project(index, INTEL_POINTS, "BUILDING_GOV_SPIES", EGYPT_CITIES, PARTNERS, routes=True)),
                         (AMANI, project(index, AMANI_POINTS, "UNIT_SPY", EGYPT_CITIES, PARTNERS, routes=True)),
                         (TRANSFER, project(index, TRANSFER_POINTS, "UNIT_SPY", EGYPT_CITIES, PARTNERS, routes=True)),
                         (EGYPT, project(index, EGYPT_POINTS, "UNIT_SPY", EGYPT_CITIES, PARTNERS)),
                         (ESCAPE, project(index, ESCAPE_POINTS, "DISTRICT_THEATER"))):
        total += len(points)
        if path.exists():
            assert json.loads(path.read_text(encoding="utf-8")) == points
        else:
            path.write_text(json.dumps(points, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Replay the same four turns after changing the governor report. The duplicate
    # endpoint verifies determinism and does not enlarge the benchmark corpus.
    original, replay = project(index, [("EI", 353), ("EJ", 152)], REPAIR_ITEMS, CITIES, [2],
                               routes=True, governors=True, queues=True)
    assert all(original[k] == replay[k] for k in ("world", "turn", "frames"))
    test_trajectory()
    test_alliance_envoys_and_spy_overlap()
    test_spy_training_and_concurrent_assignments()
    test_operation_escape_return_and_redeployment()
    test_congress_with_concurrent_arrival_and_spy_training()
    test_occupied_district_pauses_intelligence_agency_without_losing_progress()
    test_amani_establishment_and_manual_envoy_have_distinct_costs()
    test_transfer_congress_production_and_spy_return()
    test_hong_kong_governor_spies_and_congress()
    test_congress_transition_with_two_active_spies()
    test_first_contact_during_spy_return_and_third_spy_completion()
    test_flood_repairs_policy_income_and_request_aid()
    test_mali_orders_are_independent_of_prices_and_keep_progress_after_occupation()
    test_mali_repair_progress_survives_blockers_and_envoy_spending()
    test_maya_access_and_relationship_change_independently_during_congress_and_travel()
    test_reload_and_amanis_arrival_when_listening_post_ends()
    test_merchant_route_capacity_and_owls_envoys_survive_distinct_transitions()
    test_embassy_refusal_spy_escape_pledge_and_congress_policy()
    test_three_partners_and_transfer_of_envoy_influence()
    test_simultaneous_spy_arrival_recruitment_and_district_repairs()
    test_harbor_escape_promotion_and_same_turn_interruption()
    test_congress_aid_alliance_expiry_and_commerce()
    test_final_trade_replacement_and_mission_beyond_terminal_turn()
    test_geneva_two_spies_one_plot_and_owner_scoped_governor()
    test_two_trade_bonuses_and_one_manual_envoy_while_aid_is_suspended()
    test_voting_with_split_city_orders_and_envoy_spent()
    test_same_budget_does_not_prove_same_favor_debit_or_ballot()
    test_wonder_resume_preserves_envoys_counterspy_and_congress()
    test_egypt_repair_then_resume_after_reload_and_turn_change()
    replay_spy_notice(index)
    test_new_ballot_branch_and_arriving_spy()
    test_changed_envoy_and_production_survive_score_boundary()
    print(f"Verified {total} live observations against raw receipts")
