"""Run/span tracing into SQLite. Schema lives in ../trace.sql, shared with ts/."""
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from .tools import read_shared


@dataclass(frozen=True)
class Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input + other.input,
            self.output + other.output,
            self.cache_read + other.cache_read,
            self.cache_write + other.cache_write,
        )


def usage_of(u) -> Usage:
    return Usage(
        u.input_tokens,
        u.output_tokens,
        u.cache_read_input_tokens or 0,
        u.cache_creation_input_tokens or 0,
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(v):
    return None if v is None else json.dumps(v, separators=(",", ":"))


class Tracer:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None)  # autocommit: a crash keeps what was traced
        self.db.row_factory = sqlite3.Row
        self.db.executescript(read_shared("trace.sql"))

    def start_run(self, version: str, case_id: str | None, model: str) -> str:
        run_id = str(uuid.uuid4())
        self.db.execute(
            "INSERT INTO runs (id, version, case_id, model, started_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, version, case_id, model, now_iso()),
        )
        return run_id

    def span(self, run_id: str, *, kind: str, name: str, started_at: str, latency_ms: float,
             parent_id: int | None = None, usage: Usage | None = None,
             input=None, output=None, error: str | None = None) -> int:
        u = usage or Usage()
        cur = self.db.execute(
            """INSERT INTO spans (run_id, parent_id, kind, name, started_at, latency_ms, input_tokens, output_tokens,
                 cache_read_tokens, cache_write_tokens, input, output, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, parent_id, kind, name, started_at, round(latency_ms),
             u.input if usage else None, u.output if usage else None,
             u.cache_read if usage else None, u.cache_write if usage else None,
             _json(input), _json(output), error),
        )
        return cur.lastrowid

    def end_run(self, run_id: str, *, stop_reason: str, turns: int, usage: Usage, latency_ms: float) -> None:
        self.db.execute(
            """UPDATE runs SET ended_at = ?, stop_reason = ?, turns = ?, input_tokens = ?, output_tokens = ?,
                 cache_read_tokens = ?, cache_write_tokens = ?, latency_ms = ? WHERE id = ?""",
            (now_iso(), stop_reason, turns, usage.input, usage.output, usage.cache_read, usage.cache_write,
             round(latency_ms), run_id),
        )
