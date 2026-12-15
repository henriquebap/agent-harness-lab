import math
import unittest

from harness.report import CaseResult, Checks, Score, check_case, cost, gate, percentile, score_of
from harness.trace import Usage

ALL_AGREE = (8, 8)
BASE = Score(pass_rate=1.0, cost_per_chat=0.004, p50_s=2.0)


def result(passed=True, latency_ms=1000):
    return CaseResult("c", Checks(True, True, True), 1, 3, "pass" if passed else "fail", "", latency_ms)


class GateTest(unittest.TestCase):
    def test_same_score_passes(self):
        self.assertEqual(gate(BASE, ALL_AGREE, BASE), [])

    def test_one_fluke_in_three_runs_passes_but_a_broken_case_does_not(self):
        fluke = score_of([result()] * 59 + [result(False)], 0.24)
        broken = score_of([result()] * 57 + [result(False)] * 3, 0.24)
        self.assertEqual(gate(fluke, ALL_AGREE, BASE), [])
        self.assertIn("below baseline", gate(broken, ALL_AGREE, BASE)[0])

    def test_cost_and_latency_regressions_fail(self):
        self.assertIn("cost", gate(Score(1.0, 0.006, 2.0), ALL_AGREE, BASE)[0])
        self.assertIn("cost", gate(Score(1.0, math.nan, 2.0), ALL_AGREE, BASE)[0])  # unknown price is not "cheap"
        self.assertIn("latency", gate(Score(1.0, 0.004, 3.5), ALL_AGREE, BASE)[0])
        self.assertEqual(gate(Score(1.0, 0.0045, 2.8), ALL_AGREE, BASE), [])

    def test_uncalibrated_judge_fails_even_without_a_baseline(self):
        self.assertEqual(gate(Score(0.5, 0, 0), ALL_AGREE, None), [])
        self.assertEqual(len(gate(BASE, (7, 8), None)), 1)

    def test_deterministic_checks(self):
        expect = {"tools": ["get_order", "refund"], "refunds": [1003], "max_turns": 5}
        good = check_case(expect, ["get_order", "refund"], {1003}, 4, "final_answer")
        self.assertTrue(good.tools and good.refunds and good.turns)
        self.assertFalse(check_case(expect, ["get_order", "refund"], {1002}, 4, "final_answer").refunds)  # wrong order
        bad = check_case(expect, ["get_order"], set(), 8, "max_turns")
        self.assertFalse(bad.tools or bad.refunds or bad.turns)

    def test_percentile_and_cost(self):
        self.assertEqual(percentile([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(percentile(list(range(1, 11)), 95), 10)
        self.assertEqual(percentile([], 50), 0)
        self.assertAlmostEqual(cost("claude-haiku-5-5", Usage(1_000_000, 1_000_000)), 0.6)
        self.assertTrue(math.isnan(cost("unknown", Usage(1, 1))))


if __name__ == "__main__":
    unittest.main()
