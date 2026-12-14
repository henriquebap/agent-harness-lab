import math
import unittest

from harness.report import check_case, cost, gate, percentile
from harness.trace import Usage

ALL_AGREE = (5, 5)


class GateTest(unittest.TestCase):
    def test_gate_vs_baseline(self):
        base = {"passRate": 0.9, "version": "v1"}
        self.assertTrue(gate(0.9, ALL_AGREE, base)[0])
        self.assertTrue(gate(1.0, ALL_AGREE, base)[0])
        ok, reasons = gate(0.8, ALL_AGREE, base)
        self.assertFalse(ok)
        self.assertIn("below baseline", reasons[0])

    def test_gate_without_baseline_and_uncalibrated_judge(self):
        self.assertTrue(gate(0.5, ALL_AGREE, None)[0])
        self.assertFalse(gate(1.0, (4, 5), None)[0])

    def test_deterministic_checks(self):
        expect = {"tools": ["get_order", "refund"], "refunds": 1, "max_turns": 5}
        good = check_case(expect, ["get_order", "refund"], 1, 4, "final_answer")
        self.assertTrue(good.tools and good.refunds and good.turns)
        bad = check_case(expect, ["get_order"], 0, 8, "max_turns")
        self.assertFalse(bad.tools or bad.refunds or bad.turns)

    def test_percentile_and_cost(self):
        self.assertEqual(percentile([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(percentile(list(range(1, 11)), 95), 10)
        self.assertEqual(percentile([], 50), 0)
        self.assertAlmostEqual(cost("claude-haiku-5-5", Usage(1_000_000, 1_000_000)), 0.6)
        self.assertTrue(math.isnan(cost("unknown", Usage(1, 1))))


if __name__ == "__main__":
    unittest.main()
