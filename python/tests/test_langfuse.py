"""Drives the real Langfuse SDK with an in-memory exporter: no account and no network."""
import asyncio
import json
import unittest
from unittest import mock

import httpx
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from harness.agent import run_session
from harness.langfuse_mirror import LangfuseMirror, from_env, trace_id
from harness.tools import open_store
from harness.trace import Tracer
from tests.mock import scripted, text, tool_use


class LangfuseMirrorTest(unittest.TestCase):
    def test_same_tree_usage_and_score_reach_langfuse(self):
        exporter, posts = InMemorySpanExporter(), []

        def server(request: httpx.Request) -> httpx.Response:
            posts.append(request)
            return httpx.Response(207, json={"successes": [], "errors": []})

        client = Langfuse(public_key="pk-test", secret_key="sk-test", base_url="http://localhost:9",
                          span_exporter=exporter, tracer_provider=TracerProvider(),
                          httpx_client=httpx.Client(transport=httpx.MockTransport(server)))
        mirror = LangfuseMirror(client)
        create, _ = scripted([
            tool_use(("get_order", {"order_id": 1003}), ("refund", {"order_id": 1003, "reason": "x"})),
            text("Please confirm."),
        ])
        tracer = Tracer(":memory:", mirror)
        s = asyncio.run(run_session(["refund 1003"], create=create, store=open_store(), tracer=tracer,
                                    case_id="demo", model="claude-sonnet-5-5"))
        tracer.score(s.run_id, "passed", 1.0, "fine")
        mirror.flush()

        spans = {sp.name: sp for sp in exporter.get_finished_spans()}
        kind = lambda sp: sp.attributes["langfuse.observation.type"]  # noqa: E731
        self.assertEqual({f"{sp.context.trace_id:032x}" for sp in spans.values()}, {trace_id(s.run_id)})
        root, order, guard = spans["demo"], spans["get_order"], spans["refund_needs_confirmation"]
        self.assertEqual([kind(x) for x in (root, order, guard)], ["agent", "tool", "guardrail"])
        calls = [sp for sp in exporter.get_finished_spans() if sp.name == "claude-sonnet-5-5"]
        self.assertEqual([kind(c) for c in calls], ["generation", "generation"])
        self.assertEqual({c.parent.span_id for c in calls}, {root.context.span_id})
        self.assertEqual({order.parent.span_id, guard.parent.span_id}, {calls[0].context.span_id})
        self.assertEqual(json.loads(calls[0].attributes["langfuse.observation.usage_details"])["cache_read_input_tokens"], 100)
        self.assertIn("Please confirm.", root.attributes["langfuse.observation.output"])
        self.assertTrue(any(b'"passed"' in p.content for p in posts), "score was not sent")

    def test_off_without_keys(self):
        with mock.patch.dict("os.environ", {"LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": ""}):
            self.assertIsNone(from_env())


if __name__ == "__main__":
    unittest.main()
