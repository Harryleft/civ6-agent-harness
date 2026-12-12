"""Finite policy state space. Reuse only the read-only query, never an action."""
from itertools import product
from time import perf_counter

from civ_api import lua as lq, narrate
from test_policy_lua_execution import PolicyConn


def check_policy_states():
    conn = PolicyConn()
    queries = [conn.lua.compile(lq.build_policies_query(key)) for key in (None, "POLICY_GREAT_PERSON")]
    configure = conn.lua.eval("""function(kind, layout, faith, changed, cost, balance, lock, old, reject)
        GameInfo.Policies[7].GovernmentSlotType = GameInfo.GovernmentSlots[kind].GovernmentSlotType
        slotTypes[3], numSlots = layout, layout == 0 and 0 or 4
        GlobalParameters.GOVERNMENT_UNLOCK_WITH_FAITH = faith
        policyMade, unlockCost = changed, cost
        goldBalance, faithBalance = faith == 0 and balance or 0, faith == 1 and balance or 0
        locked[7], obsolete[7], rejected[7] = lock, old, reject
    end""")
    flags = (False, True)
    amounts = ((0, 0), (70, 69.99), (70, 70), (70, 70.01))
    cases = product((10, 20, 30, 40, 50), (20, 40, 0), (0, 1), flags, amounts, flags, flags, flags)
    count = 0
    for case in cases:
        kind, layout, faith, changed, (cost, balance), lock, old, reject = case
        configure(kind, layout, faith, changed, cost, balance, lock, old, reject)
        plan = bool(layout) and (balance >= cost if cost else not changed)
        eligible = not (lock or old or reject) and (layout == 20 or layout == 40 and kind in (10, 30, 40))
        for targeted, query in enumerate(queries):
            conn.rows.clear()
            query()
            gov = lq.parse_policies_response(conn.rows)
            report = narrate.narrate_policies(gov)
            cards = {p.policy_type: p for p in gov.available_policies}
            assert gov.policy_unlock_currency == ("FAITH" if faith else "GOLD"), case
            assert gov.policy_unlock_balance == balance and gov.can_change_now is plan, case
            assert len(cards) == gov.coverage["shown"] == report.count("[can add now "), case
            for key in cards:
                assert report.count(f"({key})") == 1, (case, key)
            assert ("POLICY_GREAT_PERSON" in cards) == (targeted or eligible), case
            if targeted:
                assert len(cards) == 1 and cards["POLICY_GREAT_PERSON"].can_use_now is (eligible and plan), case
            count += 1
    assert not conn.submissions and not conn.unlocks
    return count


def test_policy_states():
    assert check_policy_states() == 3840


if __name__ == "__main__":
    start = perf_counter()
    n = check_policy_states()
    elapsed = perf_counter() - start
    print(f"{n} queries in {elapsed:.4f}s, {n / elapsed:.0f} queries/s")
