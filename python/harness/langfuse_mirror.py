"""Sends the same trace to Langfuse, to see the tree, the tokens and the scores in a UI.

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set. The loop does not know it exists: Tracer calls it.
Langfuse also has auto-instrumentation for the Anthropic SDK; here each event is sent by hand to show what a trace is.
"""
import math
import os
from typing import Any

from .report import cost
from .trace import Span, Usage

# Our span kinds, in Langfuse's vocabulary.
TYPES = {"model": "generation", "tool": "tool", "guardrail": "guardrail"}
RETRIEVAL_TOOLS = {"recall_conversations"}


def from_env():
    """A LangfuseMirror when the keys are set, else None."""
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    from langfuse import Langfuse  # imported only when used: it pulls in OpenTelemetry

    return LangfuseMirror(Langfuse())


def trace_id(run_id: str) -> str:
    """Same id in both places: a `runs.id` from SQLite without the dashes is the Langfuse trace id."""
    return run_id.replace("-", "")


def _text(content) -> str:
    return "\n".join(b["text"] for b in content or [] if b["type"] == "text")


def _usage_details(u: Usage) -> dict[str, int]:
    return {"input": u.input, "output": u.output, "cache_read_input_tokens": u.cache_read,
            "cache_creation_input_tokens": u.cache_write}


class LangfuseMirror:
    def __init__(self, client):
        self.client = client
        self.roots: dict = {}  # run id -> the "agent" observation at the top of the tree
        self.observations: dict[int, Any] = {}  # id(Span) -> its observation, kept for the children

    def start_run(self, run_id: str, version: str, case_id: str | None, model: str) -> None:
        self.roots[run_id] = self.client.start_observation(
            trace_context={"trace_id": trace_id(run_id)}, name=case_id or "chat", as_type="agent", version=version,
            metadata={"run_id": run_id, "model": model, "source": "eval" if case_id else "chat"},
        )

    def start_span(self, sp: Span) -> None:
        root = self.roots[sp.run_id]
        parent = self.observations.get(id(sp.parent), root) if sp.parent else root
        if sp.kind == "model" and isinstance(sp.input["content"], str):
            root.update(input=sp.input["content"])  # the customer's latest message
        as_type = "retriever" if sp.name in RETRIEVAL_TOOLS else TYPES[sp.kind]
        self.observations[id(sp)] = parent.start_observation(name=sp.name, as_type=as_type, input=sp.input)

    def end_span(self, sp: Span) -> None:
        extra = {}
        if sp.usage:
            usd = cost(sp.name, sp.usage)
            extra = {"model": sp.name, "usage_details": _usage_details(sp.usage),
                     "cost_details": None if math.isnan(usd) else {"total": usd}}
            self.roots[sp.run_id].update(output=_text(sp.output))
        if sp.error:
            extra |= {"level": "ERROR", "status_message": sp.error}
        elif sp.kind == "guardrail":
            extra |= {"level": "WARNING", "status_message": "blocked"}
        self.observations[id(sp)].update(output=sp.output, **extra).end()

    def end_run(self, run_id: str, stop_reason: str, turns: int) -> None:
        self.roots.pop(run_id).update(metadata={"stop_reason": stop_reason, "turns": turns}).end()
        self.observations.clear()  # ponytail: one run at a time; key by run id if runs ever overlap

    def score(self, run_id: str, name: str, value: float, comment: str) -> None:
        self.client.create_score(trace_id=trace_id(run_id), name=name, value=value, comment=comment or None)

    def flush(self) -> None:
        self.client.flush()
