"""把封存的地块和部落坐标绘成双比例六角格示意图，北向上。"""
from math import sqrt

from verify import ORIGIN, PORT, STARTS, SEASON, distances, rows, tiles

INK, PAPER, DIM = "#101e26", "#fbecd0", "#aec4c8"
RED, GOLD, BLUE = "#eb6447", "#ffd37c", "#78e2e7"
svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="960" viewBox="0 0 1440 960">',
       '<title>03 四面蛮营 · V4 地狱版 · 四关锁城与五国起点</title>',
       '<rect width="1440" height="960" fill="#0b161e"/>',
       '<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">']


def label(x, y, msg, size=18, color=PAPER, align="start", weight=400):
    svg.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
               f'text-anchor="{align}" font-weight="{weight}">{msg}</text>')


def circle(x, y, radius, color, border=INK):
    svg.append(f'<circle cx="{x}" cy="{y}" r="{radius}" fill="{color}" stroke="{border}" stroke-width="2"/>')


def line(x, y, x2, y2):
    svg.append(f'<path d="M{x} {y} L{x2} {y2}" stroke="#304653"/>')


def project(p, local=True):
    x, y = p
    cx, cy, w = (419, 516, 40) if local else (861, 183, 7.1)
    return round(cx + (x + y % 2 / 2 - (33 if local else 0)) * w, 2), round(
        cy + ((22 if local else 45) - y) * w * sqrt(3) / 2, 2)


def shade(row):
    t = row[3]
    if row[11] == "true" and "MOUNTAIN" in t:
        return "#384454"
    if "COAST" in t:
        return "#287889"
    if "OCEAN" in t:
        return "#183d55"
    if "DESERT" in t:
        return "#806346"
    if "SNOW" in t or "TUNDRA" in t:
        return "#829599"
    if "GRASS" in t:
        return "#477760"
    return "#77774d"


def field(board, local):
    radius = distances(board)
    w = 40 if local else 7.1
    h = w / sqrt(3)
    groups = {}
    for p, r in board.items():
        if local and radius[p] > 9:
            continue
        x, y = project(p, local)
        path = (f"M{x} {y-h:.2f}l{w/2} {h/2:.2f}v{h:.2f}l{-w/2} {h/2:.2f}"
                f"l{-w/2} {-h/2:.2f}v{-h:.2f}Z")
        groups.setdefault(shade(r), []).append(path)
    for color, paths in groups.items():
        stroke = INK if local else color
        svg.append(f'<path d="{"".join(paths)}" fill="{color}" stroke="{stroke}" '
                   f'stroke-width="{1.3 if local else .42}"/>')


def detail(board):
    field(board, True)
    resources = {"HORSES": "马", "IRON": "铁", "CATTLE": "牛", "RICE": "稻",
                 "WHEAT": "麦", "FISH": "鱼", "GYPSUM": "膏", "CRABS": "蟹"}
    for p, d in distances(board).items():
        if d > 9:
            continue
        x, y = project(p)
        r = board[p]
        if "MOUNTAIN" in r[3]:
            svg.append(f'<path d="M{x-10} {y+6}l10 -15 10 15 -10 -6Z" fill="#8d9ba6"/>')
        elif r[8] == "true":
            circle(x-12, y+7, 3, BLUE, BLUE)
        key = r[5].removeprefix("RESOURCE_")
        if key in resources:
            label(x, y+6, resources[key], 17, PAPER, "middle", 700)
    for kind, _, a, b, *_ in rows("tribes"):
        if kind == "scout":
            x, y = project((int(a), int(b)))
            circle(x+10, y-10, 6, GOLD)
    for kind, a, b, *_ in rows("barbs"):
        if kind in ("UNIT_WARRIOR", "UNIT_BARBARIAN_HORSEMAN"):
            x, y = project((int(a), int(b)))
            circle(x, y, 12, "#692e2b", RED)
            label(x, y+5, "骑" if "HORSE" in kind else "战", 14, PAPER, "middle")
    for point, name in zip([(33, 26), (37, 22), (33, 18), (29, 22), PORT], "北东南西港"):
        x, y = project(point)
        circle(x, y, 17, RED)
        label(x, y+6, name, 17, INK, "middle", 700)
    x, y = project(ORIGIN)
    circle(x, y, 18, GOLD)
    label(x, y+6, "罗", 17, INK, "middle", 700)
    label(419, 162, "北   /   马场", 18, GOLD, "middle", 700)
    label(419, 886, "南   /   铁矿", 18, GOLD, "middle", 700)
    label(50, 278, "西   /   河谷粮道", 17, GOLD)
    label(788, 278, "东   /   海峡", 17, GOLD, "end")


def world(board):
    field(board, False)
    for row in rows("audit"):
        if row[0] == "P" and row[2].startswith("LEADER_MINOR_CIV"):
            circle(*project(tuple(map(int, row[-2:])), False), 4, "#a7e1e4")
    for i, pos in enumerate(STARTS.values()):
        x, y = project(pos, False)
        circle(x, y, 12, RED if i else GOLD)
        label(x, y+5, str(i), 14, INK, "middle", 700)
    entries = (
        ("图拉真", "罗马", "起点", "四口封锁，河畔立城"),
        ("蒙特祖玛", "阿兹特克", "10 格", "西侧粮道，雄鹰战士"),
        ("成吉思汗", "蒙古", "12 格", "北口争夺两处马场"),
        ("亚历山大", "马其顿", "13 格", "西南夹击，抢占河谷"),
        ("恰卡", "祖鲁", "12 格", "南线铁矿与后续兵团"),
        ("哈拉尔德", "挪威", "15 格", "隔海相望，威胁东港"),
    )
    for i, (name, civ, dist, desc) in enumerate(entries):
        y = 548 + 54*i
        circle(870, y-6, 13, RED if i else GOLD)
        label(870, y-1, str(i), 14, INK, "middle", 700)
        label(897, y, name, 17, PAPER, weight=700)
        label(1004, y, civ, 16, DIM)
        label(1096, y, dist, 16, GOLD)
        label(1174, y, desc, 16)
        line(855, y+19, 1388, y+19)


def render():
    board = tiles()
    label(44, 61, "四面蛮营   /   四关锁城", 34, PAPER, weight=700)
    label(1392, 55, "绝境挑战    01  /  03      ·      V4  地狱版      ·      T1", 19, GOLD, "end")
    line(44, 88, 1396, 88)
    line(819, 115, 819, 920)
    label(44, 134, "01     罗马周边  ·  九环", 21, weight=700)
    label(787, 134, "北向上    /    每格一地块", 16, DIM, "end")
    label(852, 134, "02     世界格局  ·  74 × 46", 21, weight=700)
    label(1386, 134, "浅蓝点为城邦", 16, DIM, "end")
    detail(board)
    world(board)
    label(44, 929, "红底为营地，均有枪兵    /    暗红为巡兵    /    金点为侦察兵    /    青点为临河地格", 16, DIM)
    label(852, 878, "格距按初始位置计算，含水域和山地。", 16, DIM)
    label(852, 909, "各国威胁为地形推演，外交与进军由原生 AI 决定。", 16, DIM)
    svg.append("</g></svg>")
    (SEASON / "地图/03-V4.svg").write_text("\n".join(svg) + "\n", encoding="utf-8")


if __name__ == "__main__":
    render()
