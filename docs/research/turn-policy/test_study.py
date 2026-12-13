"""Small independent oracles; no real game or runtime dependencies."""
from itertools import product
import unittest

import study


def hits(plan, needs):
    a, b, c = (n >= t for n, t in zip(plan, needs, strict=True))
    # +2 to ourselves and +1 for predicting that resolution, +1 each other hit.
    return 16 + int(a) + int(b) + 3 * int(c) >= 20


class ProofChecks(unittest.TestCase):
    def test_archived_ballot(self):
        study.verify_congress()
        self.assertEqual(len(study.plans(219)), 597)
        self.assertEqual(study.cost(study.HISTORY), 216)

    def test_all_boxes(self):
        # Evaluate all threshold triples for each plan once. Prefix the
        # histogram of maximum threshold to obtain all smaller boxes.
        for plan in study.plans(219):
            histogram = [0] * 13
            for needs in product(range(1, 13), repeat=3):
                if hits(plan, needs):
                    histogram[max(needs)] += 1
            for size in (6, 8, 10, 12):
                self.assertEqual(sum(histogram[:size+1]), study.box_score(plan, size))

    def test_first_failure(self):
        for plan in study.plans(219):
            for total in range(11):
                if any(not hits(plan, (1+x, 1+y, 1+total-x-y))
                       for x in range(total+1) for y in range(total+1-x)):
                    break
            else:
                self.fail("Missing failure witness")
            self.assertEqual(total-1, study.radius(plan))

    def test_budget_edges(self):
        for budget, attainable in ((207, 7), (208, 8), (219, 8), (259, 8), (260, 9)):
            self.assertEqual(study.radius(study.robust(budget)), attainable)

    def test_neither_dominates(self):
        robust = study.robust(219)
        self.assertEqual(study.cost(robust), 208)
        self.assertTrue(hits(study.HISTORY, (1, 1, 10)))
        self.assertFalse(hits(robust, (1, 1, 10)))
        self.assertFalse(hits(study.HISTORY, (5, 4, 1)))
        self.assertTrue(hits(robust, (5, 4, 1)))

    def test_signal_uses_only_its_bin(self):
        levels = range(1, 11)
        for axis in range(3):
            counts = []
            for plan in study.plans(219):
                # Assign all successful cells to their observable bins.
                hits_by_level = [0] * 10
                for needs in product(levels, repeat=3):
                    if hits(plan, needs):
                        hits_by_level[needs[axis]-1] += 1
                counts.append(hits_by_level)
            for bins in ([[i] for i in levels], [levels], *(
                    [range(1, k+1), range(k+1, 11)] for k in range(1, 10))):
                total, choices = study.observe_axis(axis, bins)
                best = sum(max(sum(row[i-1] for i in group) for row in counts) for group in bins)
                self.assertEqual(total, best)
                self.assertEqual(len(choices), len(bins))
        with self.assertRaises(ValueError):
            study.observe_axis(0, [[1], [1, 2]])

    def test_break_even_counts(self):
        _, ((low, _), (high, _)) = study.observe_axis(2, [range(1, 7), range(7, 11)])
        cells = list(product(range(1, 11), repeat=3))
        self.assertEqual(sum(hits(low if z <= 6 else high, (x, y, z)) for x, y, z in cells), 790)
        self.assertEqual(sum(hits(high if z <= 6 else low, (x, y, z)) for x, y, z in cells), 348)
        self.assertEqual(max(study.box_score(p, 10) for p in study.plans(219)), 648)

    def test_conditional_plans_against_all_policies(self):
        for count in range(1, 4):
            for cases in product(product("ab", range(3)), repeat=count):
                def score(first, a, b):
                    reserves = [a if signal == "a" else b for signal, _ in cases]
                    distances = [31 + 2 * max(0, first-lost) + extra
                                 for (_, lost), extra in zip(cases, reserves)]
                    return sum(d >= 33.5 for d in distances), -(first*count + sum(reserves))
                best = max(score(*p) for p in product(range(3), range(2), range(2)))
                found, first, policy = study.schedule(cases)
                self.assertEqual(found, best)
                self.assertEqual(score(first, policy.get("a"), policy.get("b")), best)

    def test_no_future_leakage(self):
        self.assertEqual(study.schedule([("?", 0), ("?", 1)])[0], (2, -6))
        self.assertEqual(study.schedule([("ok", 0), ("alert", 1)])[0], (2, -5))
        self.assertEqual(study.schedule([("ok", 0)])[1:], (2, {"ok": 0}))
        self.assertEqual(study.schedule([("lost", 2)])[0][0], 0)


if __name__ == "__main__":
    unittest.main()
