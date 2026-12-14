"""The harness: a hand-written tool loop with end-loop guardrails and tracing."""
import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .tools import read_shared, run_tool
from .trace import Tracer, Usage, now_iso, usage_of

SYSTEM_PROMPT = read_shared("prompt/system.md")
TOOLS_JSON = read_shared("prompt/tools.json")
TOOL_DEFS = json.loads(TOOLS_JSON)

# The version is the prompt itself: change system.md or tools.json and the eval reports a new version.
PROMPT_VERSION = "v" + hashlib.sha256((SYSTEM_PROMPT + TOOLS_JSON).encode()).hexdigest()[:7]
AGENT_MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_TURNS = 8  # model calls per session
REFUND_BLOCKED = (
    "Refund blocked by the harness: the customer has not confirmed. Ask a confirmation question naming the order, "
    'item and amount, and wait for an explicit "yes".'
)
REFUND_ALREADY_USED = (
    "Refund blocked by the harness: this confirmation was already used by an earlier refund attempt. "
    "Ask the customer to confirm again."
)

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
    human_turns: int = 0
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


# Guardrail: an explicit yes, sent in reply to the agent (never in the opening message).
# ponytail: does not check that the yes answers a question about *this* order; upgrade by recording the
# order the agent proposed to refund and matching it against the refund call.
# The whole message must be the yes ("yes", "Yes, please.", "sim"): "yes, but not 1003" or "confirmed earlier" is not.
YES = re.compile(r"^\s*(yes|yep|yeah|y|sim|confirm|confirmed)(\s*,?\s*(please|do it|go ahead))?\s*[.!]*\s*$", re.I)


def is_confirmation(human_turn: int, text: str) -> bool:
    return human_turn > 1 and YES.fullmatch(text) is not None


def _ms_since(t0: float) -> float:
    return (time.perf_counter() - t0) * 1000


async def run_turn(s: Session, text: str) -> str:
    """One customer message in, loop until a final answer or a guardrail stops it.

    ponytail: the session is mutated in place; it is the loop's state and nothing else holds it.
    """
    s.human_turns += 1
    confirmed = is_confirmation(s.human_turns, text)
    refund_attempted = False
    s.messages.append({"role": "user", "content": text})

    while True:
        if s.turns >= s.max_turns:
            return _stop(s, "max_turns")

        started_at, t0 = now_iso(), time.perf_counter()
        try:
            res = await s.create(
                model=s.model,
                max_tokens=1024,
                # Prompt caching: tools + system prompt are the stable prefix of every call.
                system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                tools=TOOL_DEFS,
                messages=s.messages,
            )
        except Exception as err:  # noqa: BLE001 - any API failure ends the run, traced, never silently
            s.error = f"{type(err).__name__}: {err}"
            s.tracer.span(s.run_id, kind="model", name=s.model, started_at=started_at,
                          latency_ms=_ms_since(t0), error=s.error)
            return _stop(s, "error")

        s.turns += 1
        usage = usage_of(res.usage)
        s.usage = s.usage + usage
        content = [b.model_dump(exclude_none=True) for b in res.content]
        model_span = s.tracer.span(s.run_id, kind="model", name=res.model, started_at=started_at,
                                   latency_ms=_ms_since(t0), usage=usage, input=s.messages[-1], output=content)
        s.messages.append({"role": "assistant", "content": content})

        if res.stop_reason != "tool_use":
            return _stop(s, "final_answer" if res.stop_reason == "end_turn" else f"model_{res.stop_reason}")

        results = []
        for block in content:
            if block["type"] != "tool_use":
                continue
            # One yes buys at most one refund attempt.
            blocked = REFUND_BLOCKED if not confirmed else REFUND_ALREADY_USED if refund_attempted else None
            results.append(_call_tool(s, block, model_span, blocked))
            if block["name"] == "refund":
                refund_attempted = True
        s.messages.append({"role": "user", "content": results})


def _call_tool(s: Session, block: dict, parent_id: int, refund_blocked: str | None) -> dict:
    started_at = now_iso()
    if block["name"] == "refund" and refund_blocked:
        s.tracer.span(s.run_id, parent_id=parent_id, kind="guardrail", name="refund_needs_confirmation",
                      started_at=started_at, latency_ms=0, input=block["input"])
        return {"type": "tool_result", "tool_use_id": block["id"], "content": refund_blocked, "is_error": True}
    t0 = time.perf_counter()
    result = run_tool(s.store, block["name"], block["input"])
    s.tools_called.append(block["name"])
    s.tracer.span(s.run_id, parent_id=parent_id, kind="tool", name=block["name"], started_at=started_at,
                  latency_ms=_ms_since(t0), input=block["input"], output=result.content,
                  error=result.content if result.is_error else None)
    return {"type": "tool_result", "tool_use_id": block["id"], "content": result.content, "is_error": result.is_error}


def _stop(s: Session, reason: str) -> str:
    s.stop_reason = reason
    return reason


def end_session(s: Session) -> Session:
    s.latency_ms = _ms_since(s.started_at)
    s.tracer.end_run(s.run_id, stop_reason=s.stop_reason or "error", turns=s.turns, usage=s.usage,
                     latency_ms=s.latency_ms)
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
