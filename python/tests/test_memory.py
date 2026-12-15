import asyncio
import tempfile
import unittest
from pathlib import Path

from harness.agent import run_session
from harness.memory import recall
from harness.tools import open_store, run_tool
from harness.trace import Tracer
from tests.mock import scripted, text, tool_use


def chat(store, *responses, turns=("hi",)):
    create, _ = scripted(list(responses))
    return asyncio.run(run_session(list(turns), create=create, store=store, tracer=Tracer(":memory:")))


class MemoryTest(unittest.TestCase):
    def test_a_conversation_is_remembered_across_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "memory.db")
            first = open_store(path)
            chat(first, tool_use(("get_order", {"order_id": 1001})), text("It shipped."), turns=["where is 1001?"])
            first.close()
            second = open_store(path)
            past = recall(second, "C-101")  # C-101 was never typed: it came from the order
            self.assertEqual([(e["customer_said"], e["outcome"]) for e in past], [("where is 1001?", "It shipped.")])
            self.assertEqual(len(recall(second, "C-103")), 1)  # the fixture is seeded once, not on every open
            second.close()

    def test_unknown_or_mixed_customers_are_not_saved(self):
        store = open_store()
        count = lambda: store.execute("SELECT COUNT(*) FROM memory.episodes").fetchone()[0]  # noqa: E731
        before = count()
        chat(store, text("Hello!"))
        chat(store, tool_use(("get_order", {"order_id": 1001}), ("get_order", {"order_id": 1003})), text("Both found."))
        order_of_c102 = tool_use(("get_order", {"order_id": 1003}))
        chat(store, order_of_c102, text("Delivered."), turns=["I'm c-101, where is 1003?"])
        self.assertEqual(count(), before)

    def test_malformed_tool_input_does_not_break_the_session(self):
        s = chat(open_store(), tool_use(("list_complaints", {"customer_id": ["C-101"]})), text("Which customer?"))
        self.assertEqual(s.stop_reason, "final_answer")

    def test_recall_returns_only_that_customer_newest_first_and_capped(self):
        store = open_store()
        for day in range(1, 8):
            store.execute("INSERT INTO memory.episodes (customer_id, happened_at, customer_said, outcome) "
                          "VALUES ('C-101', ?, ?, 'ok')", (f"2026-12-0{day}", f"day {day}"))
        self.assertEqual([e["customer_said"] for e in recall(store, "C-101")], [f"day {d}" for d in (7, 6, 5, 4, 3)])

    def test_recall_tool_validates_the_customer_id(self):
        self.assertTrue(run_tool(open_store(), "recall_conversations", {"customer_id": "' OR 1=1"}).is_error)


if __name__ == "__main__":
    unittest.main()
