import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import eval as ev
from harness.shared import read_shared
from harness.trace import Tracer
from tests.mock import scripted, text, tool_use

CASE = {"id": "status", "turns": ["where is 1001?"], "rubric": "says shipped",
        "expect": {"tools": ["get_order"], "refunds": [], "max_turns": 3}}
CALIBRATION = [{"id": "cal", "expected": "fail", "rubric": "r", "transcript": "t"}]


def verdict(value):
    return tool_use(("verdict", {"reason": "because", "verdict": value}))


def one_run(judged="pass", calibration="fail"):
    return [tool_use(("get_order", {"order_id": 1001})), text("It shipped."), verdict(judged), verdict(calibration)]


class EvalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.baseline = Path(tmp.name) / "baseline.json"
        files = {"golden/cases.json": json.dumps([CASE]), "golden/calibration.json": json.dumps(CALIBRATION)}
        for target, fake in ((("harness.eval.read_shared"), files.__getitem__), ("harness.eval.AGENT_MODEL", "claude-sonnet-5-5")):
            p = mock.patch(target, fake)
            p.start()
            self.addCleanup(p.stop)

    def evaluate(self, responses, *, runs=1, save=False):
        create, _ = scripted(responses)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = asyncio.run(ev.evaluate(create, Tracer(":memory:"), runs=runs, save_baseline=save,
                                           baseline_path=self.baseline))
        return code, out.getvalue()

    def test_save_then_pass_then_regress(self):
        self.assertEqual(self.evaluate(one_run(), save=True)[0], 0)
        self.assertEqual(json.loads(self.baseline.read_text())["score"]["pass_rate"], 1.0)
        # Latency of a mock is noise around zero, so give the gate a realistic number to compare with.
        saved = json.loads(self.baseline.read_text())
        self.baseline.write_text(json.dumps({**saved, "score": {**saved["score"], "p50_s": 60}}))
        self.assertEqual(self.evaluate(one_run())[0], 0)
        code, report = self.evaluate(one_run(judged="fail"))
        self.assertEqual(code, 1)
        self.assertIn("gate           FAIL: pass rate 0.0%", report)

    def test_uncalibrated_judge_fails_and_never_becomes_the_baseline(self):
        self.assertEqual(self.evaluate(one_run(calibration="pass"))[0], 1)
        self.assertEqual(self.evaluate(one_run(calibration="pass"), save=True)[0], 1)
        self.assertFalse(self.baseline.exists())

    def test_a_model_without_a_price_never_becomes_the_baseline(self):
        with mock.patch("harness.eval.AGENT_MODEL", "unknown"):
            self.assertEqual(self.evaluate(one_run(), save=True)[0], 1)
        self.assertFalse(self.baseline.exists())

    def test_runs_repeat_the_golden_set(self):
        a, b = one_run(), one_run(judged="fail")
        _, report = self.evaluate(a[:3] + b, runs=2)
        self.assertRegex(report, r"status .* 1/2")
        self.assertIn("1/2 (50.0%)", report)

    def test_cli_needs_a_key_and_a_positive_number_of_runs(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ev.main([]), 2)
            with self.assertRaises(SystemExit):
                ev.main(["--runs", "0"])


class GoldenFilesTest(unittest.TestCase):
    def test_cases_are_well_formed(self):
        tools = {t["name"] for t in json.loads(read_shared("prompt/tools.json"))}
        cases = json.loads(read_shared("golden/cases.json"))
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        for c in cases:
            self.assertLessEqual(set(c["expect"]["tools"]), tools, c["id"])
            self.assertIsInstance(c["expect"]["refunds"], list, c["id"])
            self.assertTrue(c["turns"] and c["rubric"], c["id"])


if __name__ == "__main__":
    unittest.main()
