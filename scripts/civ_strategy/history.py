import csv
import json
import re
from datetime import datetime
from itertools import groupby
from pathlib import Path

from scripts.civ_eval.archive import align, match_info
from scripts.civ_eval.measure import PROJECTS, panels

PROJECT_IDS = {name: "PROJECT_LAUNCH_" + suffix for suffix, name in PROJECTS.items()}
PROJECT = re.compile(
    r"^  (.+?): (\w+)(?: \| ([\d.]+)% \| (\d+) turns \| ([^|\n]+?))?"
    r" \| prerequisite (TECH_\w+) \(researched=(True|False)\)", re.M
)
RACE = re.compile(
    r"^  ([^:\n]+): space race observed \| (\d+) completed spaceport\(s\) \| (\d+)/(\d+) VP"
    r"(?: \| near requirement \(>=75%\))? \| completed milestones (\d+)", re.M
)
CITY = re.compile(
    r"^  (.+?) \(pop \d+\) at [^\n]+? Prod ([\d.]+) Gold [^\n]+?Building: (.+?) \| [^\n]*?\[id:(\d+)\]", re.M
)
QUOTE = re.compile(
    r"^  (\w+)( \[REPAIR\])?(?: at \(\d+,\d+\))? \(production [\d.]+, (\d+) turns\b", re.M
)


def victory_panel(text, turn):
    players = panels(text)
    if not any("speed" in p for p in players.values()):
        return None
    for name, p in players.items():
        p.update(name=name, science_vp=p.get("vp"), science_vp_needed=p.get("limit"),
                 science_rate=p.get("speed"), spaceports=p.get("ports"), milestones=None,
                 techs_researched=p.get("techs"), military_strength=p.get("military"),
                 science_yield=p.get("science"), culture_yield=p.get("culture"), num_cities=p.get("cities"))
    for name, visiting, required in re.findall(r"^  (.+?): tourism .*?visiting tourists (\d+)/(\d+)", text, re.M):
        if name in players:
            players[name].update(culture_visiting=int(visiting), culture_required=int(required))
    projects = []
    for name, status, pct, eta, city, tech, has in PROJECT.findall(text):
        project = next((ident for token, ident in PROJECT_IDS.items() if token in name), None)
        if project:
            projects.append(dict(project_type=project, name=name, status=status,
                                 progress_pct=float(pct) if pct else None, turns_remaining=int(eta) if eta else None,
                                 city_name=city, tech_prereq=tech, has_tech=has == "True"))
    return dict(turn=turn, players=list(players.values()), space_projects=projects)


def city_panel(text):
    cities = []
    for name, production, queue, cid in CITY.findall(text):
        item, _, eta = queue.partition(" (")
        cities.append(dict(city_id=int(cid), name=name, production=float(production),
                           currently_building="QUEUE_CURRENT_ITEM_UNKNOWN" if item == "unknown" else item,
                           production_turns_left=int(eta.split()[0]) if eta.endswith(" turns)") else None))
    if text == "No cities." or text.startswith(f"{len(cities)} cities:"):
        return cities


def turn_frame(turn, ours, rows):
    frame = dict(turn=turn, ours=ours, cities=[], victory=None, wars=None, production={}, source={},
                 intel=[], intel_source=None)
    ordered = rated = pending = False
    for row in rows:
        n, tool, text = row["seq"], row["tool"], row["result"]
        outcome = row.get("outcome") or {}
        data = outcome.get("data") or {}
        if row["turn"] != turn:
            raise ValueError("Mixed turns")
        if tool == "end_turn":
            if outcome.get("status") in ("pending", "unknown") or data.get("pending"):
                pending = True
            elif outcome.get("status") == "confirmed" and data.get("to_turn") == turn:
                pending = False
        if pending:
            continue
        if tool == "set_city_production":
            ordered = True
        if (row.get("handoff") is not None or data.get("terminal") or data.get("provisional")
                or outcome.get("status") not in (None, "confirmed", "observed", "ready")
                or text.startswith(("Provisional", "Error:", "ERR:"))):
            continue
        if (tool == "end_turn" and outcome.get("status") == "confirmed"
                and data.get("to_turn") == turn and not frame["intel"]):
            for name, ports, vp, limit, count in RACE.findall(text):
                frame["intel"].append(dict(name=name, spaceports=int(ports), science_vp=int(vp),
                                           science_vp_needed=int(limit), science_rate=None, milestones=int(count)))
                frame["intel_source"] = n
        panel = victory_panel(text, turn) if tool == "get_victory_progress" else None
        if panel and not rated:
            frame.update(intel=[p.copy() for p in panel["players"]], intel_source=n)
            rated = True
        if ordered:
            continue
        if panel:
            frame["victory"] = panel
            frame["source"]["victory"] = n
        if tool == "get_game_overview" and data.get("turn") == turn:
            if match := re.match(rf"Turn {turn}/\d+ \| (.+?) \(", text):
                frame["ours"] = match[1]
        cities = city_panel(text) if tool == "get_cities" else None
        if tool == "get_game_snapshot" and outcome.get("status") == "ready":
            snap = data["data"]
            if snap["overview"]["turn"] == snap["identity"]["turn"] == turn:
                frame["ours"] = snap["overview"]["civ_name"]
                if len(snap["cities"]) == snap["overview"]["num_cities"]:
                    cities = [{k: c[k] for k in ("name", "city_id", "production", "currently_building",
                                                  "production_turns_left")} for c in snap["cities"]]
        if cities is not None:
            frame["cities"] = cities
            frame["source"]["cities"] = n
        if tool == "get_diplomacy" and re.match(r"\d+ civilizations:", text):
            frame["wars"] = re.findall(r"^  (\S.*?) \(.+?\) — WAR .*?\*\*AT WAR\*\*", text, re.M)
            frame["source"]["wars"] = n
        if tool == "get_city_production":
            cid = row["params"]["city_id"]
            frame["production"][cid] = [
                dict(name=item, item_name=item, turns=int(eta), can_produce=True, is_repair=bool(repair))
                for item, repair, eta in QUOTE.findall(text) if int(eta) > 0
            ]
            frame["source"][f"production_{cid}"] = n
    return frame


def indexed_rows(game, index, actions):
    rows, files = [], {}
    for seq, item in enumerate(index, 1):
        ref = item["原文件与行"]
        file, line = ref.rsplit(":", 1)
        if Path(file).name != file or not file.endswith(".jsonl") or int(line) < 1:
            raise ValueError(ref)
        if file not in files:
            files[file] = (actions / file).read_bytes().splitlines()
        row = json.loads(files[file][int(line) - 1])
        when = datetime.fromisoformat(row["timestamp"]).timestamp()
        if (seq != int(item["局内序号"]) or row["tool"] != item["工具"] or row["timestamp"] != item["时间 UTC"]
                or (rows and rows[-1]["time"] >= when)):
            raise ValueError(f"Index mismatch: {ref}")
        rows.append(dict(row, ref=ref, seq=seq, time=when))
    files.clear()
    span = dict(game, origin=rows[0]["time"], duration=rows[-1]["time"] - rows[0]["time"])
    for item, row in zip(index, align(span, rows), strict=True):
        if row["turn"] != int(item["回合"]) or str(row.get("handoff", "")) != item["交接观测回合"]:
            raise ValueError(f"Turn mismatch: {row['ref']}")
        yield row


def load_history(archive: Path, actions: Path):
    frames, labels = {}, {}
    with (archive / "评测/工具索引.csv").open(encoding="utf-8-sig", newline="") as stream:
        for key, index in groupby(csv.DictReader(stream), lambda r: r["关卡"]):
            if not re.fullmatch(r"\d\d", key) or key in frames:
                raise ValueError(f"Invalid game: {key}")
            game = match_info(archive / "核对" / f"{key}-A")
            rows = indexed_rows(game, list(index), actions)
            frames[key] = []
            ours = None
            for turn, calls in groupby(rows, lambda r: r["turn"]):
                frame = turn_frame(turn, ours, calls)
                frames[key].append(frame)
                ours = frame["ours"]
            labels[key] = dict(turn=game["end"], victory_type=game["verdict"],
                               is_defeat=game["defeat"], winner=game["winner"])
    return frames, labels
