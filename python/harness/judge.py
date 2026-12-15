"""LLM-as-judge with a small model, forced to answer through a tool so the verdict is always structured."""
import json
import os
from dataclasses import dataclass

from .shared import read_shared
from .trace import Usage, usage_of

JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "claude-haiku-5-5")
JUDGE_PROMPT = read_shared("prompt/judge.md")
VERDICT_TOOL = {
    "name": "verdict",
    "description": "Record the grading decision.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {"type": "string", "description": "One sentence explaining the decision."},
            "verdict": {"type": "string", "enum": ["pass", "fail"]},
        },
        "required": ["reason", "verdict"],
    },
}


@dataclass(frozen=True)
class Verdict:
    verdict: str  # "pass" | "fail" | "error" (the judge call failed: never a pass, never agreement)
    reason: str
    usage: Usage


async def judge(create, rubric: str, transcript: str) -> Verdict:
    res = await create(
        model=JUDGE_MODEL,
        max_tokens=400,
        system=JUDGE_PROMPT,
        tools=[VERDICT_TOOL],
        tool_choice={"type": "tool", "name": "verdict"},
        messages=[{"role": "user", "content": f"<rubric>\n{rubric}\n</rubric>\n\n<transcript>\n{transcript}\n</transcript>"}],
    )
    call = next((b for b in res.content if b.type == "tool_use"), None)
    if call is None:
        raise RuntimeError("judge returned no verdict")
    verdict = "pass" if call.input.get("verdict") == "pass" else "fail"
    return Verdict(verdict, call.input.get("reason", ""), usage_of(res.usage))


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b["text"] if b["type"] == "text" else f"[{b['type']}]" for b in content or [])


def render_transcript(messages: list) -> str:
    lines = []
    for m in messages:
        who = "Customer" if m["role"] == "user" else "Agent"
        if isinstance(m["content"], str):
            lines.append(f"{who}: {m['content']}")
            continue
        for b in m["content"]:
            if b["type"] == "text":
                lines.append(f"{who}: {b['text']}")
            elif b["type"] == "tool_use":
                lines.append(f"[tool call] {b['name']} {json.dumps(b['input'], separators=(',', ':'))}")
            elif b["type"] == "tool_result":
                lines.append(f"[tool result] {'(error) ' if b.get('is_error') else ''}{_result_text(b['content'])}")
    return "\n".join(lines)
