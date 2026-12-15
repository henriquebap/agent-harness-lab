"""The harness: a hand-written tool loop with end-loop guardrails, memory and tracing."""
import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .guardrails import REFUND_ALREADY_USED, REFUND_BLOCKED, confirmed_order
from .memory import remember
from .shared import read_shared
from .tools import ToolResult, run_tool
from .trace import Span, Tracer, Usage, usage_of

SYSTEM_PROMPT = read_shared("prompt/system.md")
TOOLS_JSON = read_shared("prompt/tools.json")
TOOL_DEFS = json.loads(TOOLS_JSON)

# The version is the prompt itself: change system.md or tools.json and the eval reports a new version.
PROMPT_VERSION = "v" + hashlib.sha256((SYSTEM_PROMPT + TOOLS_JSON).encode()).hexdigest()[:7]
AGENT_MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_TURNS = 8  # model calls per session

CreateMessage = Callable[..., Awaitable[Any]]  # AsyncAnthropic().messages.create, or a mock


@dataclass
class Session:
    run_id: str
    model: str
    max_turns: int
    create: CreateMessage
    store: sqlite3.Connection
    tracer: Tracer
    messages: list = field(default_factory=list)
    turns: int = 0
    tools_called: list = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str | None = None
    error: str | None = None
    started_at: float = field(default_factory=time.perf_counter)
    latency_ms: float = 0.0


def start_session(create, store, tracer, case_id=None, model=None, max_turns=MAX_TURNS) -> Session:
    model = model or AGENT_MODEL
    run_id = tracer.start_run(PROMPT_VERSION, case_id, model)
    return Session(run_id, model, max_turns, create, store, tracer)


async def run_turn(s: Session, text: str) -> str:
    """One customer message in, loop until a final answer or a guardrail stops it.

    ponytail: the session is mutated in place; it is the loop's state and nothing else holds it.
    """
    # The order this message confirms a refund for, if any: one yes buys one refund attempt of that order.
    refundable = confirmed_order(s.store, question=last_reply(s), answer=text)
    refund_attempted = False
    s.messages.append({"role": "user", "content": text})

    while True:
        if s.turns >= s.max_turns:
            return _stop(s, "max_turns")

        try:
            with s.tracer.span(s.run_id, "model", s.model, input=s.messages[-1]) as call:
                res = await s.create(
                    model=s.model,
                    max_tokens=1024,
                    # Prompt caching: tools + system prompt are the stable prefix of every call.
                    system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                    tools=TOOL_DEFS,
                    messages=s.messages,
                )
                content = [b.model_dump(exclude_none=True) for b in res.content]
                call.output, call.usage = content, usage_of(res.usage)
        except Exception as err:  # noqa: BLE001 - any API failure ends the run, traced, never silently
            s.error = f"{type(err).__name__}: {err}"
            return _stop(s, "error")

        s.turns += 1
        s.usage = s.usage + call.usage
        s.messages.append({"role": "assistant", "content": content})

        if res.stop_reason != "tool_use":
            return _stop(s, "final_answer" if res.stop_reason == "end_turn" else f"model_{res.stop_reason}")

        results = []
        for block in (b for b in content if b["type"] == "tool_use"):
            blocked = None
            if block["name"] == "refund":
                if refundable is None or block["input"].get("order_id") != refundable:
                    blocked = REFUND_BLOCKED
                elif refund_attempted:
                    blocked = REFUND_ALREADY_USED
                else:
                    refund_attempted = True
            results.append(_call_tool(s, block, call, blocked))
        s.messages.append({"role": "user", "content": results})


def _call_tool(s: Session, block: dict, parent: Span, blocked: str | None) -> dict:
    """Run one tool, or hand the guardrail's reason back to the model as a tool error."""
    kind, name = ("guardrail", "refund_needs_confirmation") if blocked else ("tool", block["name"])
    with s.tracer.span(s.run_id, kind, name, parent=parent, input=block["input"]) as sp:
        result = ToolResult(blocked, True) if blocked else run_tool(s.store, block["name"], block["input"])
        sp.output = result.content
        sp.error = result.content if result.is_error and not blocked else None
    if not blocked:
        s.tools_called.append(block["name"])
    return {"type": "tool_result", "tool_use_id": block["id"], "content": result.content, "is_error": result.is_error}


def _stop(s: Session, reason: str) -> str:
    s.stop_reason = reason
    return reason


def end_session(s: Session) -> Session:
    s.latency_ms = (time.perf_counter() - s.started_at) * 1000
    s.tracer.end_run(s.run_id, stop_reason=s.stop_reason or "error", turns=s.turns, usage=s.usage,
                     latency_ms=s.latency_ms)
    remember(s.store, s.messages, last_reply(s))
    return s


async def run_session(turns: list[str], **opts) -> Session:
    s = start_session(**opts)
    for text in turns:
        if await run_turn(s, text) != "final_answer":
            break
    return end_session(s)


def last_reply(s: Session) -> str:
    for m in reversed(s.messages):
        if m["role"] == "assistant":
            return "\n".join(b["text"] for b in m["content"] if b["type"] == "text")
    return ""
