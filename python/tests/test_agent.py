import asyncio
import unittest

from harness.agent import run_session
from harness.guardrails import is_yes
from harness.tools import open_store, refunded_orders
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
        self.assertEqual(refunded_orders(store), {1005})  # only the seeded refund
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
        self.assertEqual(refunded_orders(store), {1005, 1003})

    def refund_after(self, agent_said, order_id):
        """The agent says something, the customer answers "yes", the model calls refund. Was it refunded?"""
        store = open_store()
        create, _ = scripted([text(agent_said), tool_use(("refund", {"order_id": order_id, "reason": "x"})), text("ok")])
        run(["hello", "yes"], create, store=store)
        return status(store, order_id) == "refunded"

    def test_yes_only_confirms_the_order_the_agent_asked_about(self):
        ask = 'Refund order 1006 (Glass storage jars) for $32.00? Reply "yes" to confirm.'
        self.assertTrue(self.refund_after(ask, 1006))
        self.assertFalse(self.refund_after(ask, 1002))  # yes was for another order
        # Mentioning a second order is fine while only one has its price on the table (real reply from an eval run).
        kept = 'Refund the full $25.00 for order 1002 (Linen apron)? Reply "yes" to confirm. Order 1006 will stay as it is.'
        self.assertTrue(self.refund_after(kept, 1002))
        self.assertFalse(self.refund_after(kept, 1006))
        self.assertFalse(self.refund_after('Refund orders 1002 ($25.00) and 1006 ($32.00)? Reply "yes" to confirm.', 1006))  # ambiguous
        self.assertFalse(self.refund_after("Order 1006 was delivered. Anything else?", 1006))  # not a refund question
        for other_question in [
            "I can't refund order 1006 ($32.00). Want me to open a complaint instead?",
            'I cannot refund order 1006 ($32.00). Open a complaint instead? Reply "yes".',
            "Refund order 1006 ($32.00) or exchange it?",
        ]:
            self.assertFalse(self.refund_after(other_question, 1006), other_question)
        other_refused = 'I won\'t refund order 1006. Please confirm: refund order 1002 for $25.00? Reply "yes" to confirm.'
        self.assertTrue(self.refund_after(other_refused, 1002))
        self.assertFalse(self.refund_after(other_refused, 1006))
        undone = 'Refund order 1006 for $32.00? It can\'t be undone. Reply "yes" to confirm.'
        self.assertTrue(self.refund_after(undone, 1006))
        self.assertFalse(self.refund_after('Refund order 1006 for $10.00? Reply "yes" to confirm.', 1006))  # wrong amount shown

    def test_two_refunds_take_two_questions_and_two_yeses(self):
        store = open_store()
        refund = lambda n: tool_use(("refund", {"order_id": n, "reason": "x"}))  # noqa: E731
        create, _ = scripted([
            text('Refund order 1002 for $25.00? Reply "yes" to confirm.'), refund(1002),
            text('Order 1002 is refunded ($25.00). Refund order 1006 for $32.00 too? Reply "yes" to confirm.'), refund(1006), text("Done."),
        ])
        run(["refund both", "yes", "yes"], create, store=store)
        self.assertEqual(refunded_orders(store), {1005, 1002, 1006})

    def test_blocked_wrong_order_does_not_spend_the_yes(self):
        store = open_store()
        create, _ = scripted([
            text('Refund order 1006 for $32.00? Reply "yes" to confirm.'),
            tool_use(("refund", {"order_id": 1002, "reason": "x"})),
            tool_use(("refund", {"order_id": 1006, "reason": "x"})),
            text("Done."),
        ])
        run(["refund the jars", "yes"], create, store=store)
        self.assertEqual((status(store, 1002), status(store, 1006)), ("delivered", "refunded"))

    def test_tool_errors_go_back_to_the_model(self):
        create, calls = scripted([tool_use(("get_order", {"order_id": 9999})), text("I could not find order 9999.")])
        s = run(["where is 9999?"], create)
        self.assertEqual(s.stop_reason, "final_answer")
        result = calls[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("not found", result["content"])

    def test_only_a_bare_yes_confirms(self):
        for yes in ["yes", "Yes.", "  y ", "yes, please", "Sim!", "confirmed", "yes go ahead"]:
            self.assertTrue(is_yes(yes), yes)
        for no in ["yes, but not 1003", "Yes?", "confirmed earlier", "Simão aqui", "no", "maybe yes"]:
            self.assertFalse(is_yes(no), no)

    def test_bad_tool_input_becomes_a_tool_error(self):
        create, calls = scripted([tool_use(("get_order", {"order_id": 2**70})), text("Which order?")])
        s = run(["where is my order?"], create)
        self.assertEqual(s.stop_reason, "final_answer")
        self.assertTrue(calls[1]["messages"][-1]["content"][0]["is_error"])


if __name__ == "__main__":
    unittest.main()
