"""从实机导出重算第三关地狱版的起点、通路和单位配置。"""
import csv
import hashlib
import json
from collections import Counter, deque
from pathlib import Path

SEASON = Path(__file__).resolve().parents[2]
ROOT = SEASON / "存档/03"
DATA = ROOT / "V4/核验"
ORIGIN = (33, 22)
GATES = {(33, 26), (37, 22), (33, 18), (29, 22)}
PORT = (41, 22)
STARTS = {
    "LEADER_TRAJAN": ORIGIN, "LEADER_MONTEZUMA": (23, 22),
    "LEADER_GENGHIS_KHAN": (31, 34), "LEADER_ALEXANDER": (24, 13),
    "LEADER_SHAKA": (36, 10), "LEADER_HARDRADA": (47, 23),
}


def rows(name, folder=DATA):
    with (folder / (name + ".tsv")).open(encoding="utf-8-sig") as f:
        return list(csv.reader(f, delimiter="\t"))


def tiles(folder=DATA):
    return {(int(r[1]), int(r[2])): r for r in rows("tiles", folder)}


def adjacent(p):
    x, y = p
    for dx, dy in ((1, 0), (-1, 0), (-1, 1), (0, 1), (-1, -1), (0, -1)):
        if 0 <= y + dy < 46:
            yield ((x + dx + (y % 2 if dy else 0)) % 74, y + dy)


def distances(allowed):
    result = {ORIGIN: 0}
    todo = deque([ORIGIN])
    while todo:
        p = todo.popleft()
        for q in adjacent(p):
            if q in allowed and q not in result:
                result[q] = result[p] + 1
                todo.append(q)
    return result


def passable(board):
    return {p for p, r in board.items() if r[11] == "false"
            and r[3] not in ("TERRAIN_COAST", "TERRAIN_OCEAN")}


def camps(board):
    return {p for p, r in board.items() if r[10] == "IMPROVEMENT_BARBARIAN_CAMP"}


def space(board, radius):
    # 仅比较八环内地形，不模拟战斗、外交、边界或敌军控制区。
    land = passable(board) & {p for p, d in radius.items() if d <= 8}
    reachable = distances(land - camps(board))
    return {"可达陆格含起点": len(reachable),
            "其中距起点至少四格": sum(radius[p] >= 4 for p in reachable)}


def check():
    board = tiles()
    old = tiles(ROOT / "核验")
    radius = distances(board)
    assert len(radius) == 74 * 46 and board.keys() == old.keys()
    settings = rows("settings")
    assert settings[0][1:10] == ["74", "46", "1", "0", "S03Hell.lua", "20260334",
                                 "20260434", "RULESET_EXPANSION_2", "2"]
    assert settings[0][-1] == "500"
    assert settings[1] == ["1", "0", "DIFFICULTY_DEITY", "GAMESPEED_STANDARD", "ERA_ANCIENT"]
    assert sum(r[0].startswith("VICTORY_") and r[1] == "true" for r in settings) == 7
    assert all(r[-1] == "false" for r in settings[-8:])
    assert all(r[0].lower() != "27fdfb6e-99c0-44b6-b420-7e32a68d0403" for r in rows("mods"))
    audit = rows("audit")
    seats = [r for r in audit if r[0] == "P" and int(r[1]) < 62]
    assert len(seats) == 15 and all(r[2].startswith("LEADER_MINOR_CIV_") for r in seats[6:])
    rules = SEASON.parents[1] / "civ6_knowledge/rules/civilizations.json"
    cards = {c["id"]: c for c in json.loads(rules.read_text(encoding="utf-8"))["cards"]}

    def aggressive(leader):
        return any(r["type"] == "trait" and r.get("target") == "TRAIT_LEADER_AGGRESSIVE_MILITARY"
                   for r in cards[leader]["relations"])

    previous = [r[2] for r in rows("audit", ROOT / "核验") if r[0] == "P" and 1 <= int(r[1]) <= 5]
    assert len(previous) == 5 and not set(previous).intersection(STARTS)
    for i, (leader, pos) in enumerate(STARTS.items()):
        assert seats[i][1:5] == [str(i), leader, str(i == 0).lower(), "0"]
        assert tuple(map(int, seats[i][-2:])) == pos
        units = Counter(r[2] for r in audit if r[:2] == ["U", str(i)])
        if i:
            assert aggressive(leader), leader
            warrior = "UNIT_AZTEC_EAGLE_WARRIOR" if i == 1 else "UNIT_WARRIOR"
            assert units == {"UNIT_SETTLER": 1, warrior: 5}
        else:
            assert units == {"UNIT_WARRIOR": 1, "UNIT_SETTLER": 1}
    assert board[ORIGIN][8] == "true" and rows("auditExtra")[0] == ["gold", "10"]
    assert ["UNIT_SETTLER", "33", "22", "2", "2", "true"] in settings
    assert camps(board) == GATES | {PORT}
    assert {tuple(map(int, r[1:3])) for r in rows("barbs") if r[0] == "UNIT_SPEARMAN"} == camps(board)
    assert Counter(r[0] for r in rows("barbs")) == {
        "UNIT_SCOUT": 5, "UNIT_SPEARMAN": 5, "UNIT_WARRIOR": 4, "UNIT_BARBARIAN_HORSEMAN": 1}
    assert {tuple(map(int, r[2:4])) for r in rows("tribes") if r[0] == "tribe"} == camps(board)
    land = passable(board)
    assert distances(land - GATES).keys() == {
        p for p, d in radius.items() if d <= 2
    } | {(33, 25), (33, 19), (30, 22), (36, 22)}
    for gate in GATES:
        assert radius[gate] == 4
        assert max(radius[p] for p in distances(land - (GATES - {gate}))) > 8
    for p, r in board.items():
        if radius[p] <= 8:
            assert "GOODY" not in r[10]
        if radius[p] <= 4:
            assert r[5] not in ("RESOURCE_HORSES", "RESOURCE_IRON")
    assert board[33, 27][5] == "RESOURCE_HORSES" and board[33, 17][5] == "RESOURCE_IRON"
    assert board[27, 22][8] == "true" and board[26, 22][5] == "RESOURCE_CATTLE"
    assert all(board[x, 22][3] in ("TERRAIN_COAST", "TERRAIN_OCEAN") for x in range(42, 47))
    sums = {}
    for path, expected in [(ROOT, "0876e37dd55861baed6f37c8de73125770154f0ca66d73ded9f8c305d154cc76"),
                           (ROOT / "V4", "a0d95437c9d361acb1fcb65d065a408b4ef7923f7209250dfa216b32b5b355d0")]:
        save, = path.glob("*.Civ6Save")
        sums[save.name] = hashlib.sha256(save.read_bytes()).hexdigest()
        assert sums[save.name] == expected
    return {"SHA256": sums, "八环内不穿营地": {"V3": space(old, radius), "V4": space(board, radius)},
            "拥有进攻型军事特性的对手数": {"V3": sum(map(aggressive, previous)),
                                      "V4": sum(map(aggressive, list(STARTS)[1:]))},
            "直线格距": {k: radius[p] for k, p in STARTS.items()},
            "最近城邦格距": min(radius[tuple(map(int, r[-2:]))] for r in seats[6:])}


if __name__ == "__main__":
    result = json.dumps(check(), ensure_ascii=False, indent=2)
    (DATA / "checks.json").write_text(result + "\n", encoding="utf-8")
    print(result)
