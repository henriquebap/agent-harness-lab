"""Talk to the agent yourself. Traced to python/traces.db, remembered in python/memory.db. Empty line quits.

Usage: uv run --env-file ../.env python -m harness.chat
"""
import asyncio
import sys
from pathlib import Path

from anthropic import AsyncAnthropic

from . import langfuse_mirror
from .agent import AGENT_MODEL, PROMPT_VERSION, end_session, last_reply, run_turn, start_session
from .shared import PYTHON_DIR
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


async def chat(create, data_dir: Path = PYTHON_DIR, mirror=None) -> None:
    tracer = Tracer(str(data_dir / "traces.db"), mirror)
    s = start_session(create, open_store(str(data_dir / "memory.db")), tracer, max_turns=40)
    print(f'Kettle & Clay support · prompt {PROMPT_VERSION} · {AGENT_MODEL}. Try "where is order 1001?". Empty line quits.')
    try:
        while text := (await asyncio.to_thread(_read_line)).strip():
            stop = await run_turn(s, text)
            print(f"agent> {last_reply(s)}")
            if stop != "final_answer":
                print(f"[harness stopped the session: {stop}{f' ({s.error})' if s.error else ''}]")
                break
    finally:  # Ctrl+C too: the trace is closed and the conversation is remembered
        end_session(s)
        tracer.flush()
        print(f"trace: run {s.run_id} in python/traces.db ({s.turns} model calls)")


def main() -> None:
    asyncio.run(chat(AsyncAnthropic().messages.create, mirror=langfuse_mirror.from_env()))


if __name__ == "__main__":
    main()
