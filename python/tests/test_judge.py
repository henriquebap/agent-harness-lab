import asyncio
import unittest

from harness.eval import safe_judge
from harness.judge import judge, render_transcript
from tests.mock import scripted, text, tool_use


def verdict(value, reason="because"):
    return tool_use(("verdict", {"reason": reason, "verdict": value}))


class JudgeTest(unittest.TestCase):
    def test_answers_through_a_forced_tool_and_sees_rubric_and_transcript(self):
        create, calls = scripted([verdict("pass")])
        v = asyncio.run(judge(create, "must be polite", "Agent: hi"))
        self.assertEqual((v.verdict, v.reason, v.usage.input), ("pass", "because", 10))
        self.assertEqual(calls[0]["tool_choice"], {"type": "tool", "name": "verdict"})
        self.assertIn("must be polite", calls[0]["messages"][0]["content"])
        self.assertIn("Agent: hi", calls[0]["messages"][0]["content"])

    def test_anything_but_pass_is_a_fail(self):
        create, _ = scripted([verdict("mostly")])
        self.assertEqual(asyncio.run(judge(create, "r", "t")).verdict, "fail")

    def test_a_broken_judge_is_an_error_not_a_verdict(self):
        no_tool, _ = scripted([text("looks good to me")])
        api_down, _ = scripted([])
        self.assertEqual(asyncio.run(safe_judge(no_tool, "r", "t")).verdict, "error")
        self.assertEqual(asyncio.run(safe_judge(api_down, "r", "t")).verdict, "error")

    def test_transcript_shows_tool_calls_results_and_errors(self):
        out = render_transcript([
            {"role": "user", "content": "where is 9999?"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "get_order", "input": {"order_id": 9999}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": "Not found.", "is_error": True}]},
            {"role": "assistant", "content": [{"type": "text", "text": "I can't find it."}]},
        ])
        self.assertEqual(out.splitlines(), [
            "Customer: where is 9999?", '[tool call] get_order {"order_id":9999}',
            "[tool result] (error) Not found.", "Agent: I can't find it.",
        ])


if __name__ == "__main__":
    unittest.main()
