"""Talk to the agent yourself. Every message is traced to python/traces.db. Empty line quits.

Usage: uv run --env-file ../.env python -m harness.chat
"""
import asyncio
import sys
from pathlib import Path

from anthropic import AsyncAnthropic

from .agent import AGENT_MODEL, PROMPT_VERSION, end_session, last_reply, run_turn, start_session
from .tools import open_store
from .trace import Tracer


def _read_line() -> str:
    try:
        line = input("you> ")
    except EOFError:  # Ctrl+D or end of piped input quits like an empty line
        return ""
    if not sys.stdin.isatty():
        print(line)  # echo piped input so the transcript reads like a chat
    return line


async def main() -> None:
    tracer = Tracer(str(Path(__file__).resolve().parents[1] / "traces.db"))
    s = start_session(AsyncAnthropic().messages.create, open_store(), tracer, max_turns=40)
    print(f'Kettle & Clay support · prompt {PROMPT_VERSION} · {AGENT_MODEL}. Try "where is order 1001?". Empty line quits.')
    while text := (await asyncio.to_thread(_read_line)).strip():
        stop = await run_turn(s, text)
        print(f"agent> {last_reply(s)}")
        if stop != "final_answer":
            print(f"[harness stopped the session: {stop}{f' ({s.error})' if s.error else ''}]")
            break
    end_session(s)
    print(f"trace: run {s.run_id} in python/traces.db ({s.turns} model calls)")


if __name__ == "__main__":
    asyncio.run(main())
