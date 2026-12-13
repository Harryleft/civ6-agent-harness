"""Bounded differential test of the actual voter on FU85's price ladder."""
from bisect import bisect_right
from itertools import permutations, product
from statistics import median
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
            results.append(tuple(COSTS[params["votes"] - 1] for _, _, params in conn.operations[:-1]))
    return results


def stale_allocations(prices, fast):
    """Index by order, original balance and post-trade balance.

    1 means the old ballot exceeds the new budget. 2 means repricing
    would allow extra votes. Zero retains the old cost for this ladder.
    """
    values = list(map(sum, prices))
    bands = [values[i:i+210] for i in range(0, len(values), 210)]
    if not fast:
        return b"".join(bytes(1 if old > balance else 2 if new > old else 0
                              for old in costs for balance, new in enumerate(costs))
                        for costs in bands)
    rows = []
    for costs in bands:
        # Each plateau must start at the first balance that can pay its cost.
        # All its old balances have the same answers for every new balance.
        if costs != sorted(costs):
            raise ValueError("nonmonotone price ladder")
        start = 0
        while start < len(costs):
            assert costs[start] == start
            stop = bisect_right(costs, start, start)
            row = b"\x01" * start + bytes(stop-start) + b"\x02" * (len(costs)-stop)
            rows.append(row * (stop-start))
            start = stop
    return b"".join(rows)


def settlement_risk(prices, fast):
    """Flag false affordability when net cost replaces the upfront price.

    The three multipliers are experimental outcomes for each resolution,
    not predictions of which outcomes the AI or the game will choose.
    """
    factors = list(product((0, 1, 2), repeat=3))
    table = {}
    rows = []
    for costs in prices:
        if fast and costs in table:
            rows.append(table[costs])
            continue
        gross = sum(costs)
        outcomes = []
        for x, y, z in factors:
            net = (x*costs[0] + y*costs[1] + z*costs[2]) // 2
            if fast:
                outcomes.append(bytes(net) + b"\x01" * (gross-net) + bytes(210-gross))
            else:
                outcomes.append(bytes(net <= budget < gross for budget in range(210)))
        table[costs] = b"".join(outcomes)
        rows.append(table[costs])
    return b"".join(rows)


def test_all_orderings_and_integer_balances():
    values = sweep(True)
    assert len(values) == 1260
    flags = stale_allocations(values, True)
    assert flags == stale_allocations(values, False)
    # FU85 -> FU169, and its inverse. At 208 the same requested votes still fit.
    assert flags[209 * 210 + 169] == 1 and flags[169 * 210 + 209] == 2
    assert flags[209 * 210 + 208] == 0
    assert values[169] == (84, 12, 60) and values[-210+169] == (112, 12, 40)
    risk = settlement_risk(values, True)
    assert risk == settlement_risk(values, False)
    # FW57: full, half, zero. The 90-point net would falsely permit 90..155.
    start = (169 * 27 + 2*9 + 1*3) * 210
    assert risk[start:start+210] == bytes(90) + b"\x01"*66 + bytes(54)


def benchmark(check, values):
    samples = {False: [], True: []}
    reference = None
    for trial in range(7):
        for fast in (bool(trial % 2), not bool(trial % 2)):
            start = perf_counter()
            result = check(values, fast)
            samples[fast].append(perf_counter() - start)
            if reference is None:
                reference = result
            assert result == reference
    slow, fast = map(median, samples.values())
    print(check.__name__, len(result), "flagged", result.count(1), result.count(2),
          "seconds", slow, fast, "speedup", slow / fast)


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

    benchmark(stale_allocations, values)
    benchmark(settlement_risk, values)
