import json

import pytest

from scripts.civ_learn.production import BOW, CAMPUS, POLICIES, SPEAR, TIGER, decide
from scripts.civ_learn.record import record
from scripts.civ_learn.review import select
from test_decision_domains import Egypt


def production_frame():
    frame = Egypt().read()
    sections = frame["sections"]
    sections["overview"]["data"]["num_cities"] = 1
    city = sections["cities"]["data"]["cities"][0]
    sections["cities"]["data"]["cities"] = [city]
    city.update(currently_building="nothing", production_turns_left=0, queue_size=0)
    sections.pop("production_131073")
    for player in sections["victory"]["data"]["players"]:
        player["military_strength"] = 100 if player["player_id"] == 0 else 400
    sample = next(
        r
        for r in sections["production_65536"]["data"]
        if r["item_name"] == "UNIT_BUILDER"
    )
    sections["production_65536"]["data"] = [
        dict(sample, item_name=item, category=item.split("_")[0], turns=turns)
        for item, turns in ((CAMPUS, 4), (TIGER, 2), (SPEAR, 1), (BOW, 3))
    ]
    return frame


def test_freeze_and_replay_choice(tmp_path):
    f = production_frame()
    ledger = tmp_path / "plans.jsonl"
    p = record(ledger, 17, f, "v0")
    assert p["choice"] == CAMPUS and p["eta"] == f["identity"]["turn"] + 4
    assert json.loads(ledger.read_text())["plan"] == decide(f, "v0")
    with pytest.raises(ValueError, match="duplicate"):
        record(ledger, 17, f, "v1")
    assert decide(f, "v1")["choice"] == SPEAR
    assert decide(f, "v2")["choice"] == BOW
    for rival in f["sections"]["diplomacy"]["data"]:
        rival.update(is_at_war=False, diplomatic_state="ALLIED")
    assert {decide(f, v)["choice"] for v in POLICIES} == {CAMPUS}


def test_repetition_cannot_cherry_pick():
    base = dict(version="v0", start="same", result="lost", turn=195)
    tied = dict(base, version="v1")
    held = dict(tied, result="held", turn=200)
    assert select([base, tied]) == base
    assert select([base, held, tied]) == base
    assert select([base, held, dict(held)]) == held
    with pytest.raises(ValueError, match="starting"):
        select([base, dict(held, start="other")])
    with pytest.raises(ValueError, match="Incomplete"):
        select([base, dict(held, result="pending")])


def test_holdout_windows_admit_slow_build_without_changing_preference():
    from scripts.civ_learn.holdout import POLICY, windows
    from scripts.civ_learn.production import fingerprint

    assert {v: fingerprint(v) for v in POLICY} == POLICY
    f = production_frame()
    rows = f["sections"]["production_65536"]["data"]
    next(r for r in rows if r["item_name"] == CAMPUS)["turns"] = 16
    plan = decide(f, "v0")
    comparison = windows(f, plan["values"])
    assert (
        plan["choice"] == comparison[10]["choice"] == comparison[15]["choice"] == TIGER
    )
    assert comparison[20]["choice"] == comparison[30]["choice"] == CAMPUS
    f["sections"]["overview"]["data"]["max_turns"] = f["identity"]["turn"] + 8
    assert windows(f, plan["values"])[30]["effective"] == 9


def test_holdout_keeps_survival_ties_and_rejects_wrong_pair():
    from scripts.civ_learn.holdout import compare

    left = dict(
        name="example",
        start="same",
        version="v0",
        turn=180,
        result="held",
        decisions=[dict(choice=CAMPUS, state=dict(turn=162))],
    )
    right = dict(left, version="v3", decisions=[dict(choice=BOW, state=dict(turn=162))])
    pair = compare([right, left])
    assert pair["winner"] == "tie" and pair["decisions_differ"]
    assert compare([dict(left, turn=174, result="lost"), right])["winner"] == "v3"
    with pytest.raises(ValueError, match="Unmatched"):
        compare([left, dict(right, start="different")])
    screen = dict(left, result="no_candidates", version="screen", decisions=[])
    assert compare([screen])["winner"] == "unranked"
    with pytest.raises(ValueError, match="Unpaired"):
        compare([left])


def test_zero_output_cannot_be_scored_as_defeat_or_tie():
    from scripts.civ_learn.holdout import compare
    from scripts.civ_learn.review import zero_output

    f = production_frame()
    f["sections"]["cities"]["data"]["cities"][0]["production"] = 0
    rows = f["sections"]["production_65536"]["data"]
    assert not zero_output(f)
    for row in rows:
        row["turns"] = None
    assert zero_output(f)
    left = dict(
        name="example", start="same", version="v0", result="interrupted", decisions=[]
    )
    right = dict(left, version="v3")
    assert compare([left, right])["winner"] == "unranked"
    assert compare([left, dict(right, result="held", turn=180)])["winner"] == "unranked"


def test_local_risk_and_rolling_production(tmp_path):
    from scripts.civ_learn import tactical
    from scripts.civ_learn.review import V4

    f = production_frame()
    data = {k: v["data"] for k, v in f["sections"].items()}
    for p in data["diplomacy"]:
        p.update(is_at_war=False, diplomatic_state="UNFRIENDLY")
    ring = "  (14,9): PLAINS [CITY_CENTER]\n" + "\n".join(
        f"  ({x},{y}): GRASS"
        for x, y in ((13, 9), (15, 9), (14, 8), (15, 8), (14, 10), (15, 10))
    )
    player = next(p for p in data["diplomacy"] if p["has_met"])
    unit = dict(
        owner_id=player["player_id"],
        x=24,
        y=9,
        unit_type="UNIT_TREBUCHET",
        distance=1,
        ranged_strength=45,
        combat_strength=20,
    )
    data["threats"][:] = [unit]
    p = record(tmp_path / "p", 4, f, "v4", area=ring)
    assert p == tactical.decide(f, ring) and p["policy"] == V4
    assert p["horizon"] == 20 and p["choice"] == CAMPUS
    assert len(p["options"][CAMPUS]["steps"]) == 3
    unit["x"] = 16
    assert tactical.decide(f, ring)["horizon"] == 10
    assert tactical.decide(f, ring.replace("GRASS", "GRASS_MOUNTAIN"))["horizon"] == 20
    player.update(is_at_war=True, diplomatic_state="WAR")
    p = tactical.decide(f, ring)
    assert p["horizon"] == 3 and p["choice"] == SPEAR and p["risk"]["eta"] == 0
    with pytest.raises(ValueError, match="ring"):
        tactical.decide(f, ring.splitlines()[0])


def test_sequence_can_reverse_a_one_step_preference():
    from scripts.civ_learn.tactical import schedules

    quotes = {TIGER: 2, BOW: 3, SPEAR: 1}
    risk = dict(target=7, defenders=[BOW] * 3, level="mobilize", local=[])

    def winner(depth):
        options = schedules(quotes, quotes, risk, 10, depth)
        return max(options, key=lambda item: options[item]["score"])

    assert winner(1) == BOW and winner(3) == TIGER


@pytest.mark.contract
@pytest.mark.parametrize("fault", ["gap", "session", "unfinished"])
def test_review_needs_one_complete_session(fault):
    from scripts.civ_learn.review import batches

    def pair(seq, run, tool):
        return [
            dict(event="tool_started", sequence=seq, run_id=run, tool=tool, arguments={}),
            dict(event="tool_result", sequence=seq + 1, run_id=run, tool=tool,
                 request=seq, disposition={"status": "confirmed"}, result={}),
        ]

    opening = pair(1, "a", "load_game_save") + [dict(event="command_finished")]
    follow = pair(3, "a", "end_turn")
    group, = batches(opening + follow)
    assert [row[0] for row in group] == [2, 4]
    broken = {"gap": pair(4, "a", "end_turn"), "session": pair(3, "b", "end_turn"),
              "unfinished": follow[:1]}
    with pytest.raises(ValueError):
        list(batches(opening + broken[fault]))


def observation(seq, frame):
    return seq, "get_decision_context", "ready", {}, dict(content=[dict(type="text", text=json.dumps(frame))])


def advance(seq, **change):
    return seq, "end_turn", "confirmed", {}, dict(
        structuredContent=dict(outcome=dict(data=change)), content=[dict(text="")]
    )


def ordered_branch():
    from scripts.civ_learn.review import SAVE, SHA, review

    f = production_frame()
    identity = f["identity"]
    turn = identity["turn"]
    plan = decide(f, "v0")
    item = plan["choice"]
    load = dict(structuredContent=dict(outcome=dict(data=dict(checkpoint_verified=True, turn=turn))))
    args = dict(city_id=plan["state"]["city"], item_name=item, item_type=item.split("_")[0])
    group = [
        (2, "load_game_save", "confirmed", dict(save_name=SAVE, expected_sha256=SHA), load),
        observation(4, f),
        (6, "set_city_production", "confirmed", args, {}),
    ]
    city = f["sections"]["cities"]["data"]["cities"][0]
    city.update(currently_building=item, production_turns_left=plan["eta"] - turn, queue_size=1)
    group.append(observation(8, f))

    def replay(*events, stop=turn + 2):
        return review(group + list(events), {4: plan}, civilization=identity["civilization"],
                      seed=identity["seed"], start=turn, stop=stop, allow_interruption=True)

    return replay, f


@pytest.mark.contract
def test_held_branch_accepts_only_confirmed_save():
    replay, f = ordered_branch()
    turn = f["identity"]["turn"]
    for section in ("overview", "victory"):
        f["sections"][section]["data"]["turn"] = turn + 1
    f["identity"]["turn"] += 1
    events = advance(10, from_turn=turn, to_turn=turn + 1), observation(12, f)
    held = replay(*events, stop=turn + 1)
    assert held["result"] == "held" and held["proof"] == 12
    assert replay(*events, (14, "save_game", "confirmed", {}, {}), stop=turn + 1) == held
    with pytest.raises(ValueError):
        replay(*events, (14, "save_game", "unknown", {}, {}), stop=turn + 1)


@pytest.mark.contract
def test_reopened_turn_keeps_order():
    replay, f = ordered_branch()
    turn = f["identity"]["turn"]
    end = advance(12, terminal=True, is_defeat=False)
    branch = replay(advance(10, reopened=True, from_turn=turn, to_turn=turn), end)
    assert branch["result"] == "won" and branch["turn"] == turn
    assert branch["decisions"][0]["readback"] == 8
    with pytest.raises(ValueError):
        replay(advance(10, reopened=True, from_turn=turn, to_turn=turn + 1), end)


@pytest.mark.contract
@pytest.mark.parametrize("reason", ["idle", "busy", "join"])
def test_interrupted_orders_preserve_readback(reason):
    replay, f = ordered_branch()
    data = {k: v["data"] for k, v in f["sections"].items()}
    cities = data["cities"]["cities"]
    city, = cities
    if reason == "join":
        cities.insert(0, dict(city, city_id=city["city_id"] + 1, garrison_hp=1))
        data["overview"]["num_cities"] = 2
        data["blockers"][:] = [["ENDTURN_BLOCKING_CONSIDER_DISLOYAL_CITY", ""]]
    else:
        if reason == "idle":
            city.update(currently_building="nothing", queue_size=0)
        city["production"] = 0
        for row in data[f"production_{city['city_id']}"]:
            row["turns"] = None
    branch = replay(observation(10, f))
    assert branch["result"] == "interrupted" and branch["proof"] == 10
    assert branch["observations"][branch["turn"]]["hp"] == city["garrison_hp"]
    assert branch["decisions"][0]["readback"] == 8


@pytest.mark.contract
def test_unknown_head_requires_two_blocked_frames():
    replay, f = ordered_branch()
    sections = f["sections"]
    sections["cities"]["data"]["cities"][0]["currently_building"] = "QUEUE_CURRENT_ITEM_UNKNOWN"
    sections["blockers"]["data"] = [["ENDTURN_BLOCKING_PRODUCTION", ""]]
    first = observation(10, f)
    with pytest.raises(ValueError):
        replay(first)
    branch = replay(first, observation(12, f))
    assert branch["result"] == "interrupted" and branch["proof"] == 12
    assert branch["decisions"][0]["completion"] is None
    sections["blockers"]["data"] = []
    clear = observation(12, f)
    with pytest.raises(ValueError):
        replay(first, clear, (14, *first[1:]))


def defense():
    from scripts.civ_learn.play import loop

    f = production_frame()
    f["sections"]["research"] = dict(status="ready", data=dict(current_research="a", current_civic="b"))
    data = {k: v["data"] for k, v in f["sections"].items()}
    city, = data["cities"]["cities"]
    city.update(currently_building=BOW, queue_size=1, production_turns_left=2, attack_targets=[])
    data["blockers"].clear()
    units = data["units"]
    units[:] = [dict(units[0], x=city["x"], y=city["y"], unit_type="UNIT_ARCHER",
                     attacks_remaining=0, ranged_strength=25, ready_to_move=True, targets=[])]

    def commands(responses):
        sent = []

        def respond(command):
            sent.append(command)
            status = "observed" if command in responses else "not_submitted"
            return dict(sequence=len(sent), disposition=dict(status=status),
                        result=dict(content=[dict(text=responses.get(command, ""))]))

        turn = f["identity"]["turn"]
        loop(respond, None, "v0", frame=lambda _: (1, f), first=turn, last=turn + 1)
        return sent

    return data, city, units, commands


@pytest.mark.contract
@pytest.mark.parametrize("radius,civ", [(1, "埃及"), (2, "中国")], ids=["local", "outer"])
def test_stack_uses_reachable_friendly_tile(radius, civ):
    data, city, units, commands = defense()
    data["overview"]["civ_name"] = civ
    uid = units[0]["unit_id"] + 1
    units.append(dict(units[0], unit_id=uid, unit_type="UNIT_WARRIOR", ranged_strength=0))
    x, y = city["x"], city["y"]
    target = f"{uid} {x + radius} {y}"
    survey = f"map area {x} {y} --radius "
    full = f"  ({x - 1},{y}): GRASS (owned by {civ}) [my: warrior]"
    responses = {survey + "1": full}
    responses[survey + str(radius)] = full + f"\n  ({x + radius},{y}): GRASS (owned by {civ})"
    assert not any(c.startswith("unit move") for c in commands(responses))
    responses["unit path " + target] = "destination labeled current turn target_can_start=true"
    assert commands(responses)[-1] == f"unit move {target} --execute"


@pytest.mark.contract
@pytest.mark.parametrize("mode", ["ready", "city", "enemy"])
def test_garrison_orders(mode):
    _, _, units, commands = defense()
    unit, = units
    if mode == "ready":
        assert commands({}) == [f"unit fortify {unit['unit_id']} --execute"]
    else:
        target = "DISTRICT_CITY_CENTER" if mode == "city" else "UNIT_WARRIOR"
        unit.update(ready_to_move=False, moves_remaining=0, targets=[f"{target}@14,10(100hp)"])
        assert commands({}) == (["turn end --execute"] if mode == "city" else [])
