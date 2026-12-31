import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

RESULTS = {
    "VICTORY_TECHNOLOGY": "科技",
    "VICTORY_RELIGIOUS": "宗教",
    "VICTORY_DIPLOMATIC": "外交",
    "VICTORY_CULTURE": "文化",
    "VICTORY_CONQUEST": "统治",
    "VICTORY_SCORE": "分数",
    "Elimination": "淘汰",
}


def receipt(directory, name):
    path = directory / f"{name}.json"
    record = json.loads(path.read_text(encoding="utf-8"))["structuredContent"]
    return record["result"], record["outcome"]["data"]


def match_info(directory):
    key = directory.name.split("-")[0]
    start_text, start = receipt(directory, "开局回执")
    end_text, end = receipt(directory, "终局回执")
    terminal_text, final = receipt(directory, "终局状态")
    verdict = final["victory_type"]
    turn = final["observed_turn"]
    for state in (end, final):
        if (
            state.get("terminal") is not True
            or state.get("pending") is True
            or state.get("is_defeat") is not final["is_defeat"]
            or state.get("victory_type") != verdict
            or state.get("observed_turn", turn) != turn
        ):
            raise ValueError(f"{key} 终局回执不一致或仍未决")
    if (
        not verdict
        or type(final["is_defeat"]) is not bool
        or type(turn) is not int
        or turn < start["turn"]
        or start.get("checkpoint_verified") is not True
        or not start["save_name"].startswith(f"ai_challenge_{key}_")
        or not start_text.startswith(f"Loaded {start['save_name']}:")
        or end_text.split(" |")[0] != terminal_text.split(" |")[0]
    ):
        raise ValueError(f"{key} 无法确认起止状态")
    if verdict == "Elimination":
        result = "淘汰"
    elif final["is_defeat"]:
        result = "落败"
    elif verdict == "VICTORY_DIPLOMATIC":
        result = "外交未通关"
    else:
        result = "通关"
    winner = re.search(r" of (.+?) won a ", terminal_text)
    opponent = winner[1] if winner and winner[1] != "Unknown" else None
    files = [
        f.name
        for f in sorted(directory.iterdir())
        if f.suffix in {".json", ".png", ".jpg"}
    ]
    return dict(
        id=key,
        start=start["turn"],
        end=turn,
        save=start["save_name"],
        defeat=final["is_defeat"],
        verdict=verdict,
        result=result,
        victory=RESULTS.get(verdict, verdict),
        winner=opponent,
        opening=start_text,
        closing=end_text,
        terminal=terminal_text,
        files=files,
    )


def session_details(root, games, offset):
    table = (root / "十关成绩与回放.md").read_text(encoding="utf-8")
    recording = (root / "核对/obs/十关录制时间.log").read_text(encoding="utf-8")
    writes = re.findall(
        r"^(\d\d:\d\d:\d\d\.\d+): .*Writing file .*?_(\d{4}-\d\d-\d\d)_(\d\d-\d\d-\d\d)\.mkv",
        recording,
        re.M,
    )
    rows = [line for line in table.splitlines() if re.match(r"\| \[\d\d ", line)]
    if not len(writes) == len(rows) == len(games):
        raise ValueError("成绩表、OBS 录制起点与开局数量不一致")
    zone = timezone(timedelta(hours=offset))
    for game, row, (time, date, stamp) in zip(games, rows, writes):
        cells = [s.strip() for s in row.strip("|").split("|")]
        link = re.fullmatch(r"\[(\d\d) (.+?)\]\(([^/]+\.mkv)\)", cells[0])
        if (
            not link
            or link[1] != game["id"]
            or stamp != time[:8].replace(":", "-")
            or cells[2] != f"{game['start']}–{game['end']}"
            or cells[3] != "1"
        ):
            raise ValueError(f"录像顺序或对局范围不符 {row}")
        origin = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=zone)
        h, m, s = map(int, cells[6].split(":"))
        section = table.partition(f"### {link[1]} ")[2].partition("\n##")[0]
        notes = [l for l in section.splitlines()[1:] if l and not l.startswith("[")]
        game.update(
            name=link[2],
            video=link[3],
            player=cells[1],
            elapsed=cells[5],
            duration=h * 3600 + m * 60 + s,
            origin=origin.timestamp(),
            notes=notes,
            videoExists=(root / link[3]).is_file(),
        )
    return next(
        (line for line in table.splitlines() if "·" in line and "神级" in line),
        "未提供",
    )


def load_logs(folder, games, copied):
    low = games[0]["origin"]
    high = games[-1]["origin"] + games[-1]["duration"] + 90
    entries = []
    for path in sorted(folder.glob("*.jsonl")):
        if not copied and not low <= path.stat().st_mtime <= high:
            continue
        with path.open(encoding="utf-8") as stream:
            lines = [
                (i, json.loads(line))
                for i, line in enumerate(stream, 1)
                if line.strip()
            ]
        if not any(
            r["tool"]
            in {"get_turn_status", "load_game_save", "get_game_overview", "end_turn"}
            for _, r in lines
        ):
            continue
        for i, row in lines:
            row["time"] = datetime.fromisoformat(row["timestamp"]).timestamp()
            if not low <= row["time"] <= high:
                continue
            row["ref"] = f"{path.name}:{i}"
            entries.append(row)
    entries.sort(key=lambda r: r["time"])
    return entries


def align(game, entries):
    sample = [
        r for r in entries if 0 <= r["time"] - game["origin"] <= game["duration"] + 1
    ]
    starts = [i for i, r in enumerate(sample) if r["tool"] == "load_game_save"]
    if len(starts) != 1 or sample[starts[0]]["result"] != game["opening"]:
        raise ValueError(f"{game['id']} 开局日志不唯一或未匹配原回执")
    initial = sample[starts[0]].get("outcome", {})
    info = initial.get("data", {})
    if (
        initial.get("status") != "confirmed"
        or info.get("turn") != game["start"]
        or info.get("save_name") != game["save"]
        or info.get("checkpoint_verified") is not True
    ):
        raise ValueError(f"{game['id']} 开局结构化信息与归档不符")
    turn = game["start"]
    previous_time = None
    handoff = None
    for row in sample[starts[0] :]:
        outcome = row.get("outcome") or {}
        data = outcome.get("data") or {}
        if (
            row["tool"] == "end_turn"
            and outcome.get("status") == "confirmed"
            and "to_turn" in data
        ):
            target = data["to_turn"]
            if data["from_turn"] != turn or target not in (turn, turn + 1):
                raise ValueError(f"{game['id']} T{turn} 推进记录有断点 {row['ref']}")
            turn = target
            handoff = None
        if row["tool"] == "get_turn_status":
            readback = re.search(r"observed_turn=(\d+)", row["result"])
            if readback:
                observed = int(readback[1])
                handoff = observed if observed != turn else None
        if handoff is not None:
            row["handoff"] = handoff
        if previous_time is not None and row["time"] == previous_time:
            raise ValueError(f"{game['id']} 记录顺序不明 {row['ref']}")
        previous_time = row["time"]
        row["turn"] = turn
        row["sec"] = round(row["time"] - game["origin"], 3)
        yield row
        if data.get("terminal") is True:
            if (
                row["result"] != game["closing"]
                or outcome.get("status") not in ("confirmed", "observed")
                or data.get("pending") is True
                or data.get("is_defeat") is not game["defeat"]
                or data.get("observed_turn", turn) != turn
                or turn != game["end"]
                or data.get("victory_type") != game["verdict"]
            ):
                raise ValueError(f"{game['id']} 首次终局与归档不符")
            return
    raise ValueError(f"{game['id']} 缺少首次终局")


def read_archive(root: Path, actions: Path | None, offset=8, copied=False):
    games = [
        match_info(p)
        for p in sorted((root / "核对").glob("[0-9][0-9]-A"))
        if p.is_dir()
    ]
    if not games:
        raise ValueError("未发现 核对/编号-A")
    context = session_details(root, games, offset)
    entries = load_logs(actions, games, copied) if actions else []
    return context, [
        (game, list(align(game, entries)) if actions else []) for game in games
    ]
