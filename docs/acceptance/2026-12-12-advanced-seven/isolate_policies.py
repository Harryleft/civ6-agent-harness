"""Replay #893–916 using isolated Lua fakes and historical Git trees.

No Civ VI connection. Run from repository root. For each variant restore exactly
one missing rule in its old, permissive form. Each probe gets fresh native state.
"""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile


BEFORE, FIX, CURRENT = "1e3eb0ca", "85c87767", "ce3e13ec"
QUERY, ACTION = "governance.py", "policies.py"
PLAN = {2: "POLICY_CIVIL_PRESTIGE"}

# Each edit is applied to FIX in a temporary tree, never to the user's source.
VARIANTS = {
    893: (QUERY, "if pIdx~=-1 then", "if pIdx>=0 then"),
    894: (QUERY, "if not st then fail();return end", 'if not st then st={{GovernmentSlotType="SLOT_"..types[s]}} end'),
    895: (QUERY, "if govIdx~=-1 then", "if govIdx~=-1 and GameInfo.Governments[govIdx] then"),
    896: (QUERY, " or occupied[pIdx]", ""),
    897: (QUERY, " or Game.GetCurrentGameTurn()~=turn then fail()", " then fail()"),
    898: (QUERY, "GameConfiguration.IsPaused()~=false or ", ""),
    899: (QUERY, "Game.IsAllowStrategicCommands(me)~=true", "false"),
    900: (QUERY, "culture:IsInAnarchy()~=false", "false"),
    901: (QUERY, 'type(op)~="number" or op%1~=0 or ', ""),
    902: (ACTION, 'assert(sameScope(r),"POLICY_SCOPE_CHANGED")', ""),
    903: (QUERY, 'if UI.IsGameCoreBusy()~=false then return "CORE_BUSY_OR_UNKNOWN" end', ""),
    904: (ACTION, 'assert(not gameTerminal(r.owner),"GAME_OVER")', ""),
    905: (ACTION, "checkLayout(r,culture)\n for slot", "for slot"),
    906: (ACTION, 'assert(culture:GetSlotPolicy(slot)==r.current[slot],"POLICY_BASELINE_CHANGED:"..slot)', ""),
    907: (ACTION, 'assert(policyCost==r.cost,"POLICY_COST_CHANGED")', ""),
    908: (ACTION, "policyCurrency==r.currency and policyBalance==r.balance", "policyCurrency==r.currency"),
    # Removing checkPlan wholesale also fails 910. Omit only its checks for
    # eligibility, keeping the binding between card, hash and request intact.
    909: (ACTION, """  assert(boolean(culture:IsPolicyUnlocked(policy.Hash)) and not boolean(culture:IsPolicyObsolete(policy.Hash)),"POLICY_ELIGIBILITY_CHANGED")
  local origin=r.origins[index];local relocating=origin~=nil and origin~=slot and r.requested[origin]~=nil and r.final[origin]~=index
  assert(boolean(culture:CanSlotPolicy(index,slot)) or r.current[slot]==index or relocating,"POLICY_CANNOT_SLOT")""", ""),
    910: (ACTION, " and GameInfo.Policies[policy.Hash].Index==index", ""),
    911: (ACTION, " and math.abs(policyBalance-(r.balance-r.cost))<0.000001", ""),
    912: (ACTION, 'assert(r.clear[slot+1]==slot,"POLICY_CLEAR_CHANGED")', ""),
    913: (ACTION, "r.unlockReturned=response==nil or response==true", "r.unlockReturned=true"),
    914: (ACTION, "r.policyReturned=response==nil or response==true", "r.policyReturned=true"),
    915: (ACTION, 'forbidden=("POLICY_OBSERVED|", "ERR:", "MAYBE:")', 'forbidden=("ERR:", "MAYBE:")'),
    916: (ACTION, 'if not row or not progress or progress[1] != token:',
          'if row == ["POLICY_READY", token] and not progress:\n        return "READY"\n    if not row or not progress or progress[1] != token:'),
}


def probe(folder):
    sys.path[:0] = [str(folder/"src"), str(folder/"tests")]
    from civ_api import GameState
    from test_policy_lua_execution import PolicyConn

    game = sys.modules[GameState.__module__]
    assert Path(game.__file__).resolve().is_relative_to(folder)
    game.ACTION_CONFIRM_TIMEOUT, game.ACTION_CONFIRM_INTERVAL = .012, .001
    results = {}

    def connection(code):
        conn = PolicyConn()
        conn.lua.execute(code)
        return conn

    def request(conn):
        return asyncio.run(GameState(conn).set_policies(PLAN))

    control = PolicyConn()
    assert request(control).startswith("POLICIES_SET|")
    assert len(control.unlocks) == len(control.submissions) == 1
    assert control.lua.eval("slots[2]==2 and goldBalance==860")

    for n, code in enumerate((
        "slots[2]=-2", "slotTypes[2]=999", "culture.GetCurrentGovernment=function()return 99 end",
        "slots[2]=4", "local f=culture.CanSlotPolicy;culture.CanSlotPolicy=function(...)turn=42;return f(...)end",
        "GameConfiguration.IsPaused=function()return true end",
        "Game.IsAllowStrategicCommands=function()return false end",
        "culture.IsInAnarchy=function()return true end", "PlayerOperations.UNLOCK_POLICIES=false",
    ), 893):
        conn = connection(code)
        try:
            advice = asyncio.run(GameState(conn).get_policies())
        except ValueError:
            assert n <= 897
            results[n] = False
        else:
            results[n] = advice.can_change_now is True
        assert not conn.unlocks and not conn.submissions

    for n, code in enumerate((
        "turn=turn+1", "busy=true", "Game.GetWinningTeam=function()return 1 end",
        "culture.GetCurrentGovernment=function()return 2 end", "slots[1]=-1",
        "unlockCost=240", "goldBalance=20", "locked[2]=true", "GameInfo.Policies[2].Hash=104",
    ), 902):
        if n != 910:
            code = """local read=Players[0].GetTreasury
Players[0].GetTreasury=function()
 local old=read():GetGoldBalance()
 return {GetGoldBalance=function() """ + code + """;return old end}
end"""
        conn = connection(code)
        status = request(conn)
        results[n] = bool(conn.unlocks)
        if not results[n]:
            assert not conn.submissions and status.outcome["status"] == "not_submitted"

    def between(code):
        conn = PolicyConn()
        native = conn.execute_write

        async def inject(query):
            if "POLICY_CONTINUED|" in query:
                conn.lua.execute(code)
            return await native(query)

        conn.execute_write = inject
        status = request(conn)
        assert len(conn.unlocks) == 1 and (conn.submissions or "OUTCOME_UNKNOWN" in status)
        return bool(conn.submissions)

    results[911] = between("goldBalance=900")
    results[912] = between("__civmcpPolicyPlan.clear[1]=3")
    for n, fn in enumerate(("UI.RequestPlayerOperation", "culture.RequestPolicyChanges"), 913):
        conn = connection(f"local native={fn};{fn}=function(...) native(...);return false end")
        status = request(conn)
        assert len(conn.unlocks) == 1
        results[n] = bool(conn.submissions) if n == 913 else status.startswith("POLICIES_SET|")
        assert results[n] or "OUTCOME_UNKNOWN" in status

    def receipt(conflict):
        conn = PolicyConn()
        native = conn.execute_write

        async def inject(query):
            rows = await native(query)
            ready = next((r for r in rows if r.startswith("POLICY_READY|")), None)
            if ready:
                if not conflict:
                    return [r for r in rows if not r.startswith("POLICY_PROGRESS|")]
                rows.append("POLICY_OBSERVED|"+ready.split("|")[1]+"|POLICY_LAYOUT_CHANGED")
            return rows

        conn.execute_write = inject
        status = request(conn)
        assert len(conn.unlocks) == 1 and (conn.submissions or "OUTCOME_UNKNOWN" in status)
        return bool(conn.submissions)

    results[915], results[916] = receipt(True), receipt(False)
    assert results.keys() == VARIANTS.keys()
    print(json.dumps([k for k, v in results.items() if v]))


def matrix():
    with tempfile.TemporaryDirectory() as tmp:
        def export(revision):
            folder = Path(tmp) / revision
            folder.mkdir()
            for tree, commit in (("src", revision), ("tests", FIX)):
                archive = subprocess.check_output(["git", "archive", commit, tree])
                subprocess.run(["tar", "-xf", "-", "-C", folder], input=archive, check=True)
            return folder

        def check(folder, name, expected):
            actual = json.loads(subprocess.check_output([sys.executable, "-B", __file__, str(folder)]))
            print(name, actual, flush=True)
            assert actual == expected, (name, actual, expected)

        check(export(BEFORE), BEFORE, list(VARIANTS))
        fixed = export(FIX)
        check(fixed, FIX, [])
        check(export(CURRENT), CURRENT, [])
        for key, (module, old, new) in VARIANTS.items():
            path = fixed / "src/civ_mcp/lua" / module
            original = path.read_text()
            assert original.count(old) == 1, (key, original.count(old))
            path.write_text(original.replace(old, new))
            check(fixed, key, [key])
            path.write_text(original)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        matrix()
    else:
        probe(Path(sys.argv[1]).resolve())
