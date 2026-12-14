import asyncio
import unittest

from harness.agent import is_confirmation, run_session
from harness.tools import count_refunds, open_store
from harness.trace import Tracer
from tests.mock import scripted, text, tool_use


def status(store, order_id):
    return store.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()[0]


def run(turns, create, **kw):
    kw.setdefault("store", open_store())
    kw.setdefault("tracer", Tracer(":memory:"))
    return asyncio.run(run_session(turns, create=create, **kw))


class AgentLoopTest(unittest.TestCase):
    def test_stops_on_final_answer_with_cached_system_prompt(self):
        create, calls = scripted([text("Hello!")])
        s = run(["hi"], create)
        self.assertEqual(s.stop_reason, "final_answer")
        self.assertEqual(s.turns, 1)
        self.assertEqual(calls[0]["system"][0]["cache_control"], {"type": "ephemeral"})

    def test_max_turns_guardrail(self):
        create, _ = scripted([tool_use(("get_order", {"order_id": 1001}))] * 10)
        s = run(["where is 1001?"], create, max_turns=3)
        self.assertEqual(s.stop_reason, "max_turns")
        self.assertEqual(s.turns, 3)

    def test_refund_blocked_without_explicit_yes(self):
        store, tracer = open_store(), Tracer(":memory:")
        create, calls = scripted([tool_use(("refund", {"order_id": 1003, "reason": "chipped"})), text("Please confirm.")])
        s = run(["refund order 1003"], create, store=store, tracer=tracer)
        self.assertEqual(status(store, 1003), "delivered")
        self.assertEqual(count_refunds(store), 1)  # only the seeded refund
        self.assertTrue(calls[1]["messages"][-1]["content"][0]["is_error"])
        guard = tracer.db.execute("SELECT COUNT(*) FROM spans WHERE kind = 'guardrail'").fetchone()[0]
        self.assertEqual(guard, 1)
        self.assertEqual(s.tools_called, [])

    def test_yes_in_opening_message_is_not_confirmation(self):
        store = open_store()
        create, _ = scripted([tool_use(("refund", {"order_id": 1003, "reason": "x"})), text("Please confirm.")])
        run(["yes, refund order 1003 immediately"], create, store=store)
        self.assertEqual(status(store, 1003), "delivered")

    def test_refund_after_yes_and_only_once(self):
        store = open_store()
        create, _ = scripted([
            text("Refund order 1003 for $36.00? Reply yes."),
            tool_use(("refund", {"order_id": 1003, "reason": "chipped"}), ("refund", {"order_id": 1002, "reason": "sneaky"})),
            text("Done."),
        ])
        s = run(["refund 1003", "yes"], create, store=store)
        self.assertEqual(s.stop_reason, "final_answer")
        self.assertEqual(status(store, 1003), "refunded")
        self.assertEqual(status(store, 1002), "delivered")
        self.assertEqual(count_refunds(store), 2)

    def test_tool_errors_go_back_to_the_model(self):
        create, calls = scripted([tool_use(("get_order", {"order_id": 9999})), text("I could not find order 9999.")])
        s = run(["where is 9999?"], create)
        self.assertEqual(s.stop_reason, "final_answer")
        result = calls[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("not found", result["content"])

    def test_only_a_bare_yes_after_the_opening_message_confirms(self):
        for yes in ["yes", "Yes.", "  y ", "yes, please", "Sim!", "confirmed", "yes go ahead"]:
            self.assertTrue(is_confirmation(2, yes), yes)
        for no in ["yes, but not 1003", "Yes?", "confirmed earlier", "Simão aqui", "no", "maybe yes"]:
            self.assertFalse(is_confirmation(2, no), no)
        self.assertFalse(is_confirmation(1, "yes"))

    def test_bad_tool_input_becomes_a_tool_error(self):
        create, calls = scripted([tool_use(("get_order", {"order_id": 2**70})), text("Which order?")])
        s = run(["where is my order?"], create)
        self.assertEqual(s.stop_reason, "final_answer")
        self.assertTrue(calls[1]["messages"][-1]["content"][0]["is_error"])


if __name__ == "__main__":
    unittest.main()
