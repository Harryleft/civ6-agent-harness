"""Bounded differential test of the actual voter on FU85's price ladder."""
from bisect import bisect_right
from itertools import permutations
from time import perf_counter

from civ_api import build_register_wc_voter
from test_congress_eligibility import CongressConn

COSTS = [0, 4, 12, 24, 40, 60, 84, 112, 144, 180]
PLAN = [
    dict(hash=1231809326, option=1, target=6, votes=7),
    dict(hash=-1073144994, option=2, target=0, votes=3),
    dict(hash=334823573, option=1, target=0, votes=8),
]


def sweep(compile_once):
    conn = CongressConn({}, stage="STAGE1", resolutions=[
        dict(Type=plan["hash"], PossibleTargets=list(range(size)), TargetType=kind)
        for plan, size, kind in zip(PLAN, (9, 10, 4), ("GreatWorkObject", "Project", "PlayerType"), strict=True)
    ])
    conn.lua.globals().ladder = conn.lua.table_from(COSTS)
    reset = conn.lua.execute("""
        for i,res in ipairs(resolutions) do
            GameInfo.Resolutions[res.Type]={Hash=res.Type, ResolutionType="TEST_"..i}
        end
        local wc=Game.GetWorldCongress()
        Game.GetWorldCongress=function()return wc end
        Players[0].GetFavor=function()return budget end
        wc.GetVotesandFavorCost=function()
            local c={MaxVotes=0}
            for i,price in ipairs(ladder) do
                if price<=budget then c[i-1]=price;c.MaxVotes=i end
            end
            return c
        end
        return function(balance)
            budget=balance
            __civmcp_wc_request=nil;__civmcp_wc_handler=nil;__civmcp_wc_ballots=nil
        end""")
    results = []
    for order in permutations(PLAN):
        program = build_register_wc_voter(list(order))
        voter = conn.lua.compile(program) if compile_once else None
        for balance in range(210):
            reset(balance)
            conn.operations.clear()
            conn.actions.clear()
            conn.rows.clear()
            (voter or conn.lua.compile(program))()
            assert [op for _, op, _ in conn.operations] == ["vote"] * 3 + ["submit"], conn.rows
            assert conn.actions == ["continue"]
            left = balance
            for pref, (owner, _, params) in zip(order, conn.operations[:-1], strict=True):
                count = min(pref["votes"], bisect_right(COSTS, left))
                assert owner == 0 and params == pref | {"votes": count}
                left -= COSTS[count - 1]
            assert f"favor={balance-left}/{balance}" in conn.rows[0]
            results.append(balance - left)
    return results


def test_all_orderings_and_integer_balances():
    assert len(sweep(True)) == 1260


if __name__ == "__main__":
    from test_congress_budget_timeline import capture

    assert capture() == (COSTS, PLAN)
    times = []
    for cached in (False, True, True, False):
        start = perf_counter()
        values = sweep(cached)
        times.append(perf_counter() - start)
        if len(times) == 1:
            baseline = values
        assert values == baseline
    print(len(values), times, "speedup", (times[0] + times[3]) / (times[1] + times[2]))
