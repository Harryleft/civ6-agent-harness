import argparse
import collections
import json
import re
import uuid
from functools import partial
from pathlib import Path

from civ_mcp.planning import frame_from_result
from scripts.civ6_cli_relay import connect

from . import tactical
from .holdout import CASES, POLICY
from .production import POLICIES, fingerprint, situation
from .record import record
from .review import SAVE, SHA, SOURCE, V4, outcome, read, require, signature, zero_output


def msg(event):
    return event["result"]["content"][0]["text"]


def frame(do, city=65536, civilization="china", seed=20260407):
    event = do(
        f"game decision --city {city} --include research diplomacy --view structured"
    )
    require(event["disposition"]["status"] == "ready", msg(event)[:350])
    f = frame_from_result(event["result"])
    require(
        f["identity"]
        == dict(
            civilization=civilization,
            seed=seed,
            turn=f["identity"]["turn"],
            player_id=0,
        ),
        "Wrong world",
    )
    require(len(f["sections"]["cities"]["data"]["cities"]) == 1, "Stop at single-city boundary")
    require(not zero_output(f), "No production and no native ETA. Stop before ordering.")
    require(situation(f)["city"] == city, "Wrong city")
    return event["sequence"], f


def start(socket, transcript, ledger, version, holdout=None, city=65536):
    name, sha, civilization, seed, initial = SAVE, SHA, "china", 20260407, 180
    source = SOURCE
    if version == "v4":
        require(tactical.fingerprint() == V4, "Changed V4")
    if holdout:
        name = holdout
        civilization, seed, initial, source, sha = CASES[name]
        require(
            version == "v4" or (version in POLICY and fingerprint(version) == POLICY[version]),
            "Expected frozen V0, V3 or V4",
        )
    last = collections.deque(read(transcript), maxlen=2)
    begin, end = last
    require(
        begin["event"] == "tool_started"
        and begin["tool"] == "load_game_save"
        and begin["arguments"].get("save_name") == name
        and begin["arguments"].get("expected_sha256") == sha
        and ((not holdout and version != "v4") or begin["arguments"].get("source_run_id") == source)
        and end["event"] == "tool_result"
        and end["request"] == begin["sequence"]
        and end["disposition"]["status"] == "confirmed"
        and outcome(end["result"]).get("checkpoint_verified") is True,
        "Expected a just-confirmed historical load",
    )
    run = end["run_id"]

    def do(command):
        client, token = connect(socket)
        ident = str(uuid.uuid4())
        request = dict(request_id=ident, actor=version, command=command)
        if token:
            request["token"] = token
        with client:
            client.sendall((json.dumps(request) + "\n").encode())
            reply = json.loads(client.makefile("r", encoding="utf-8").readline())
        require(
            reply.get("state") == "response_received"
            and reply.get("request_id") == ident,
            "Check original request",
        )
        event = reply["events"][-1]
        require(
            event.get("run_id") == run
            and event["event"] == "tool_result"
            and not event["is_error"],
            f"Inspect relay receipt {ident}",
        )
        return event

    reader = partial(frame, city=city, civilization=civilization, seed=seed)
    seq, f = reader(do)
    require(
        f["identity"]["turn"] == initial and seq == end["sequence"] + 3,
        "Check initial state",
    )
    for e in read(transcript):
        if (
            e.get("tool") == "get_decision_context"
            and e["event"] == "tool_result"
            and e["disposition"]["status"] == "ready"
        ):
            prior = frame_from_result(e["result"])
            if prior["identity"] == f["identity"]:
                require(signature(f) == signature(prior), "Start mismatch")
                break
    loop(
        do,
        ledger,
        version,
        frame=reader,
        first=initial,
        last=initial + 20,
        decline_offers=bool(holdout) or version == "v4",
    )


def loop(
    do, ledger, version, *, frame=frame, first=180, last=200, decline_offers=False, strategy=None
):
    for _ in range(128):
        n, f = frame(do)
        s = situation(f)
        data = {k: v["data"] for k, v in f["sections"].items()}
        city = data["cities"]["cities"][0]
        obs = [
            (u["unit_id"], u["unit_type"]) for u in data["units"] if u["ready_to_move"]
        ]
        print(
            n,
            s["turn"],
            s["current"],
            s["remaining"],
            s["war"],
            s["wall"],
            s["hp"],
            data["blockers"],
            obs,
            flush=True,
        )
        if not first <= s["turn"] < last:
            return
        selection = strategy(n, f) if strategy else None
        if selection or s["current"] == "nothing":
            area = None
            if version == "v4":
                require(tactical.fingerprint() == V4, "Changed V4")
                if not s["quotes"]:
                    print("No eligible candidates", flush=True)
                    return
                probe = do(f"map area {city['x']} {city['y']} --radius 1")
                require(probe["disposition"]["status"] == "observed", "Missing terrain")
                area = msg(probe)
                n, f = frame(do)
                require(situation(f) == s, "State changed during survey")
            plan = selection if strategy else record(ledger, n, f, version, area=area)
            if not plan:
                return
            a = do(plan["command"])
            print(a["sequence"], msg(a)[:130], flush=True)
            if a["disposition"]["status"] != "confirmed":
                return
            j, after = frame(do)
            check = situation(after)
            print(j, check["current"], check["remaining"], flush=True)
            if check["current"] != plan["choice"] or check["turn"] != s["turn"]:
                return
            continue
        r = data["research"]
        if r["current_research"] == "None":
            tech = next(
                (
                    a
                    for a in [
                        "TECH_BANKING",
                        "TECH_SCIENTIFIC_THEORY",
                        "TECH_MILITARY_TACTICS",
                        "TECH_CASTLES",
                        "TECH_GUNPOWDER",
                        "TECH_PRINTING",
                    ]
                    if a in {x["tech_type"] for x in r["available_techs"]}
                ),
                None,
            )
            if (
                not tech
                or do("research set " + tech + " --execute")["disposition"]["status"]
                != "confirmed"
            ):
                return
            continue
        if r["current_civic"] == "None":
            civic = next(
                (
                    a
                    for a in [
                        "CIVIC_MEDIEVAL_FAIRES",
                        "CIVIC_MERCANTILISM",
                        "CIVIC_THE_ENLIGHTENMENT",
                        "CIVIC_NATIONALISM",
                    ]
                    if a in {x["civic_type"] for x in r["available_civics"]}
                ),
                None,
            )
            if (
                not civic
                or do("civic set " + civic + " --execute")["disposition"]["status"]
                != "confirmed"
            ):
                return
            continue
        if any(t == "UNIT_TRADER" for _, t in obs):
            uid = next(u for u, t in obs if t == "UNIT_TRADER")
            dest = msg(do(f"trade destinations {uid}"))
            previous = re.search(r"at \((\d+),(\d+)\) \[Repeat previous route\]", dest)
            if not previous:
                return
            a = do(
                f"unit action {uid} trade_route --x {previous[1]} --y {previous[2]} --execute"
            )
            if a["disposition"]["status"] != "confirmed":
                return
            continue
        if any(
            b[0] == "ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN" for b in data["blockers"]
        ):
            line = next(
                (
                    t
                    for t in msg(do("city-state list")).splitlines()
                    if "(Scientific)" in t and "[can send]" in t
                ),
                None,
            )
            if not line:
                return
            uid = line.split("[player ")[1].split("]")[0]
            if (
                do(f"city-state envoy {uid} --execute")["disposition"]["status"]
                != "confirmed"
            ):
                return
            continue
        if s["war"] and city["attack_targets"]:
            pol = msg(do("policy show"))
            if (
                "Slot 3 (Wildcard)" in pol
                and "POLICY_BASTIONS" in pol
                and "POLICY_BASTIONS"
                not in pol.split("Slot 3 (Wildcard)")[1].splitlines()[0]
            ):
                if (
                    do("policy set 3=POLICY_BASTIONS --execute")["disposition"][
                        "status"
                    ]
                    != "confirmed"
                ):
                    return
            gov = msg(do("governor list"))
            if "(GOVERNOR_THE_DEFENDER) — Unassigned" in gov:
                if (
                    do(
                        f"governor assign GOVERNOR_THE_DEFENDER {s['city']} --owner 0 --execute"
                    )["disposition"]["status"]
                    != "confirmed"
                ):
                    return
        shooters = [(f"city attack {s['city']}", city["attack_targets"])] + [
            (f"unit attack {u['unit_id']}", u["targets"])
            for u in data["units"]
            if u["ranged_strength"] > 0
            and u["attacks_remaining"] > 0
            and u["moves_remaining"] > 0
        ]
        available = collections.defaultdict(list)
        for actor, ts in shooters:
            for tile in ts:
                t = tile.split(", ")[-1]
                m = re.fullmatch(r"UNIT_\w+@(\d+),(\d+)\((\d+)hp\)", t)
                if m:
                    available[tuple(map(int, m.groups()))].append(actor)
        if available and s["war"]:
            x, y, hp = min(
                available,
                key=lambda a: (
                    a[2],
                    -len(available[a]),
                    abs(a[0] - city["x"]) + abs(a[1] - city["y"]),
                    a,
                ),
            )
            action = f"{available[x, y, hp][0]} {x} {y} --execute"
            hit = do(action)
            print(hit["sequence"], action, msg(hit)[-120:], flush=True)
            if hit["disposition"]["status"] != "confirmed":
                return
            continue
        stacked = [
            u
            for u in data["units"]
            if (u["x"], u["y"]) == (city["x"], city["y"]) and u["combat_strength"] > 0
        ]
        if len(stacked) > 1:
            movers = sorted(
                (u for u in stacked if u["moves_remaining"] > 0),
                key=lambda u: (
                    u["unit_type"] != "UNIT_WARRIOR",
                    u["ranged_strength"],
                    u["combat_strength"],
                ),
            )
            if not movers:
                return
            uid = movers[0]["unit_id"]
            moved = False
            for radius in (1, 2):
                area = msg(do(f"map area {city['x']} {city['y']} --radius {radius}"))
                destinations = []
                for line in area.splitlines():
                    tile = re.match(r"  \((\d+),(\d+)\):", line)
                    if (
                        tile
                        and f"(owned by {data['overview']['civ_name']})" in line
                        and "[my:" not in line
                        and "**[" not in line
                    ):
                        destinations.append(tuple(map(int, tile.groups())))
                for x, y in sorted(
                    destinations, key=lambda xy: (xy[0], abs(xy[1] - city["y"]))
                ):
                    path = msg(do(f"unit path {uid} {x} {y}"))
                    if (
                        "destination labeled current turn" in path
                        and "target_can_start=true" in path
                    ):
                        move = do(f"unit move {uid} {x} {y} --execute")
                        if move["disposition"][
                            "status"
                        ] != "confirmed" or f"now_at:{x},{y}" not in msg(move):
                            return
                        moved = True
                        break
                if moved:
                    break
            if not moved:
                return
            continue
        if obs and all(
            t
            in (
                "UNIT_SPEARMAN",
                "UNIT_HEAVY_CHARIOT",
                "UNIT_CROSSBOWMAN",
                "UNIT_CHINESE_CROUCHING_TIGER",
                "UNIT_WARRIOR",
                "UNIT_ARCHER",
            )
            for _, t in obs
        ):
            if (
                do(f"unit fortify {obs[0][0]} --execute")["disposition"]["status"]
                != "confirmed"
            ):
                return
            continue
        if (
            data["blockers"]
            or obs
            or city["attack_targets"]
            or any(
                not (not u["ready_to_move"] and target.startswith("DISTRICT_CITY_CENTER@"))
                for u in data["units"] if u["ranged_strength"] > 0
                for target in u["targets"]
            )
        ):
            return
        e = do("turn end --execute")
        print(e["sequence"], msg(e)[:100], flush=True)
        for i in range(8):
            if e["disposition"]["status"] not in ("pending", "unknown"):
                break
            target = e["disposition"]["next_command"]
            if target == "turn status":
                status = do("turn status")
                target = status["disposition"]["next_command"]
                if "information: NaturalDisasterPopup" in msg(status):
                    target = "popup dismiss"
            if target == "popup dismiss":
                pop = do("popup dismiss --execute")
                if "Dismissed:" not in msg(pop):
                    return
                status = do("turn status")
                target = status["disposition"]["next_command"]
                if target == "popup dismiss":
                    continue
            if target == "diplomacy pending":
                talk = msg(do("diplomacy pending"))
                who = re.search(r"session [0-9]+, player ([0-9]+)", talk)
                if not who:
                    return
                if decline_offers and "Negotiation ACCEPTABLE" in talk:
                    terms = msg(do("trade pending"))
                    offer = re.search(
                        r"Negotiation ACCEPTABLE .*?player (\d+)\nfingerprint=([a-f0-9]{64})",
                        terms,
                    )
                    if (
                        not offer
                        or offer[1] != who[1]
                        or offer[2] not in talk
                        or "1 proposal(s)" not in terms
                    ):
                        return
                    reply = do(
                        f"trade respond {who[1]} --reject --fingerprint {offer[2]} --execute"
                    )
                    if reply["disposition"]["status"] != "confirmed":
                        return
                else:
                    if "POSITIVE: 我们很乐意让全世界知道我们像朋友一样团结一致" in talk:
                        ans = do(f"diplomacy respond {who[1]} POSITIVE --execute")
                        if ans["disposition"]["status"] != "confirmed":
                            return
                        talk = msg(do("diplomacy pending"))
                        if f"player {who[1]}" not in talk:
                            return
                    if not re.search(r"Current native choices: EXIT\s*\n", talk):
                        return
                    if (
                        do(f"diplomacy respond {who[1]} EXIT --execute")["disposition"][
                            "status"
                        ]
                        != "confirmed"
                    ):
                        return
                target = "turn end"
            if target != "turn end":
                return
            e = do("turn end --execute")
            print(e["sequence"], msg(e)[:130], flush=True)
        if e["disposition"]["status"] != "confirmed" or "GAME OVER" in msg(e):
            return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="One authorized defense branch via an existing CLI relay. Stops after 20 turns, terminal or unhandled interaction."
    )
    parser.add_argument("socket", type=Path)
    parser.add_argument("transcript", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("version", choices=(*POLICIES, "v4"))
    parser.add_argument("--holdout", choices=CASES)
    parser.add_argument("--city", type=int, default=65536)
    parser.add_argument("--execute", action="store_true", required=True)
    args = parser.parse_args()
    start(
        args.socket, args.transcript, args.ledger, args.version, args.holdout, args.city
    )
