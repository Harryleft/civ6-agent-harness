"""Reproduce one historical failure at a time in disposable code, without a game.

Run from the repository root. Uses the local IU and IT logs. Results establish
separability within this witness set, not uniqueness across the full ledger.
"""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile


BEFORE = "71c7e82d"
SOURCE = "2f40cd40"
ROSTER = "lua/units.py"
ACTION = "lua/unit_transforms.py"
OBS = "planning/observations.py"
# Only the source exported to a temporary directory is changed.
VARIANTS = {
    994: ("planning/turn.py", "costs[resource] = integer(amount)", "pass"),
    995: (ROSTER, "if allowed~=true then return end", "if not allowed then return end"),
    996: (ROSTER, "local cost=u:GetUpgradeCost()", "local cost=u:GetUpgradeCost() or 0"),
    997: (ROSTER, "(info.Index~=nil and info.Index~=tgt)", "false"),
    998: (ROSTER, "if GameInfo.Units_XP2~=nil then", "if false then"),
    999: (ACTION, 'assert(r[k]==v,"UPGRADE_QUOTE_CHANGED")', ""),
    1000: (ACTION, 'assert(Events[name].Add(r.handlers[name])~=false,"OBSERVER_UNAVAILABLE")',
           "Events[name].Add(r.handlers[name])"),
    1001: (ACTION, "and original:GetX()==r.x and original:GetY()==r.y", ""),
    1002: (ACTION, "resource=wInt(resource,-1)", "resource=number(resource)"),
    1003: (ACTION, "native_integer(match[4], minimum=0)", "finite_num(match[4], minimum=0)"),
    1004: (OBS, "if None not in terms:", "if False:"),
    1005: (OBS, "units=_units(before, after)", "units={}"),
    1006: (OBS, '"score", "era_score",', '"score",'),
    1007: (OBS, '"current_research_turns", "current_civic_turns",', '"current_civic_turns",'),
}


def probe(folder):
    sys.path[:0] = [str(folder), str(Path("tests").resolve())]
    from civ_api import GameState, planning
    from test_trade_timeline import ledger
    from test_unit_upgrade_hint import UpgradeHintConn
    from test_upgrade_commit import IRON
    from test_upgrade_replacement import ReplacementConn
    from test_unit_transforms import TransformConn

    assert Path(planning.__file__).resolve().is_relative_to(folder)
    root = Path(".scratch/civ6")
    event = json.loads(ledger(root, "IT")[286])
    raw = event["result"]["content"][0]["text"]
    out = [planning.optimize(json.loads(raw), preferences=event["plan"]["preferences"])["upper"]]
    for change in ("allowed=0", "unit.GetUpgradeCost=function()return nil end", "GameInfo.Units[94].Index=12",
                   IRON.replace("u.GetUpgrade", "unit.GetUpgrade") + "stock=2;GameInfo.Resources={[7]={Index=7,ResourceType='RESOURCE_IRON'}}"):
        unit, = asyncio.run(GameState(UpgradeHintConn(change)).get_units())
        out.append(unit.can_upgrade)

    # No transport or native game is contacted. Measure command entry even if
    # confirmation subsequently fails. Use the normal pending-action protocol.
    from unittest.mock import patch
    with patch.object(sys.modules[GameState.__module__], "ACTION_CONFIRM_TIMEOUT", .01):
        for change in (
            "local add=Events.UnitUpgraded.Add;Events.UnitUpgraded.Add=function(h)add(h);cost=cost+5 end",
            "Events.UnitUpgraded.Add=function()return false end",
        ):
            conn = ReplacementConn()
            conn.lua.execute(change)
            asyncio.run(GameState(conn).upgrade_unit(655363))
            out.append(conn.lua.eval("#submissions"))
        conn = TransformConn()
        conn.lua.execute("local f=applyUpgrade;applyUpgrade=function()f();u.GetX=function()return 20 end end")
        out.append(asyncio.run(GameState(conn).upgrade_unit(196608)).startswith("UPGRADED|"))
        conn = ReplacementConn()
        conn.lua.execute(IRON + "material=-2")
        asyncio.run(GameState(conn).upgrade_unit(655363))
        out.append(conn.lua.eval("#submissions"))

        class Corrupt(ReplacementConn):
            async def execute_write(self, code):
                rows = await super().execute_write(code)
                return [line.replace("resource_quote:3,", "resource_quote:1.25,") for line in rows]

        conn = Corrupt()
        conn.lua.execute(IRON)
        out.append(asyncio.run(GameState(conn).upgrade_unit(655363)).startswith("UPGRADED|"))

    def delta(a, b):
        return planning.read_pair(root / "AdvancedSeven-20261212-IU/debug.jsonl", a, b)[1]

    out.extend([delta(30, 49)["overview"].get("gold_installments"),
                delta(72, 83).get("units", {}).get("added"),
                delta(72, 83)["overview"].get("era_score"),
                delta(157, 169).get("research", {}).get("current_research_turns")])
    print(json.dumps(dict(zip(VARIANTS, out, strict=True))))


def matrix():
    fixed = [10, False, False, False, False, 0, 0, False, 0, False,
             [[], [dict(partner_id=3, amount=4, direction="pay", duration=30, remaining_turns=30, enacted_turn=231)]],
             {"2228226": "UNIT_SUBMARINE"}, [18, 19], [2, 12]]
    broken = [20, True, True, True, True, 1, 1, True, 1, True, None, None, None, None]
    expected = dict(zip(VARIANTS, fixed, strict=True))
    counter = dict(zip(VARIANTS, broken, strict=True))
    with tempfile.TemporaryDirectory() as tmp:
        def export(version):
            target = Path(tmp) / version
            target.mkdir()
            archive = subprocess.check_output(["git", "archive", version, "src"])
            subprocess.run(["tar", "-xf", "-", "-C", target], input=archive, check=True)
            return target / "src"

        def run(folder, name, wanted):
            raw = subprocess.check_output([sys.executable, "-B", __file__, str(folder)])
            actual = {int(k): v for k, v in json.loads(raw).items()}
            assert json.dumps(actual, sort_keys=True) == json.dumps(wanted, sort_keys=True), (name, actual)
            print(name, [k for k in expected if actual[k] != expected[k]], flush=True)

        run(export(BEFORE), BEFORE, counter)
        folder = export(SOURCE)
        run(folder, SOURCE, expected)
        for number, (module, old, new) in VARIANTS.items():
            path = folder / "civ_mcp" / module
            original = path.read_text()
            assert original.count(old) == 1, number
            path.write_text(original.replace(old, new))
            run(folder, number, {**expected, number: counter[number]})
            path.write_text(original)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        matrix()
    else:
        probe(Path(sys.argv[1]).resolve())
