import asyncio
import re
import unittest
from unittest import mock

from harness.agent import run_session
from harness.memory import recall
from harness.tools import open_store
from harness.trace import Tracer
from tests.mock import scripted, text, tool_use


class TraceTest(unittest.TestCase):
    def test_run_records_stop_reason_turns_tokens_and_span_tree(self):
        tracer = Tracer(":memory:")
        create, _ = scripted([tool_use(("get_order", {"order_id": 1001})), text("It shipped.")])
        s = asyncio.run(run_session(["where is 1001?"], create=create, store=open_store(), tracer=tracer, case_id="demo"))

        run = tracer.db.execute("SELECT * FROM runs WHERE id = ?", (s.run_id,)).fetchone()
        self.assertEqual(run["case_id"], "demo")
        self.assertEqual(run["stop_reason"], "final_answer")
        self.assertEqual(run["turns"], 2)
        self.assertEqual(run["input_tokens"], 20)
        self.assertEqual(run["output_tokens"], 10)
        self.assertEqual(run["cache_read_tokens"], 200)
        self.assertRegex(run["version"], re.compile(r"^v[0-9a-f]{7}$"))

        spans = tracer.db.execute("SELECT id, parent_id, kind, name, output FROM spans ORDER BY id").fetchall()
        self.assertEqual([x["kind"] for x in spans], ["model", "tool", "model"])
        self.assertEqual(spans[1]["parent_id"], spans[0]["id"])
        self.assertEqual(spans[1]["name"], "get_order")
        self.assertIn("Ceramic pour-over kettle", spans[1]["output"])


    def test_a_broken_mirror_never_breaks_the_agent(self):
        for broken in ["start_run", "start_span", "end_span", "end_run", "score"]:
            mirror = mock.Mock(**{f"{broken}.side_effect": RuntimeError("down")})
            tracer, store = Tracer(":memory:", mirror), open_store()
            create, _ = scripted([tool_use(("get_order", {"order_id": 1001})), text("It shipped.")])
            with self.assertLogs(level="WARNING") as logs:
                s = asyncio.run(run_session(["where is 1001?"], create=create, store=store, tracer=tracer))
                tracer.score(s.run_id, "passed", 1.0)
            self.assertEqual(len(logs.output), 1, broken)
            self.assertEqual(s.stop_reason, "final_answer", broken)
            self.assertEqual(tracer.db.execute("SELECT COUNT(*) FROM spans").fetchone()[0], 3, broken)
            self.assertEqual(len(recall(store, "C-101")), 1, broken)


if __name__ == "__main__":
    unittest.main()
