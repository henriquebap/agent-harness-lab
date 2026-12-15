"""Run/span tracing into SQLite (schema in ../trace.sql), optionally mirrored to a tracing tool such as Langfuse."""
import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .shared import read_shared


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


@dataclass
class Span:
    """One event being measured. The code inside `with tracer.span(...)` fills in the result fields."""
    run_id: str
    kind: str  # model | tool | guardrail
    name: str
    parent: "Span | None" = None
    input: Any = None
    output: Any = None
    usage: Usage | None = None
    error: str | None = None
    id: int | None = None  # set when the span is written


class Tracer:
    """SQLite is the source of truth. `mirror` receives the same events (see langfuse_mirror.py), or is None."""

    def __init__(self, path: str, mirror=None):
        self.db = sqlite3.connect(path, isolation_level=None)  # autocommit: a crash keeps what was traced
        self.db.row_factory = sqlite3.Row
        self.db.executescript(read_shared("trace.sql"))
        self.mirror = mirror

    def start_run(self, version: str, case_id: str | None, model: str) -> str:
        run_id = str(uuid.uuid4())
        self.db.execute(
            "INSERT INTO runs (id, version, case_id, model, started_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, version, case_id, model, now_iso()),
        )
        self._mirror("start_run", run_id, version, case_id, model)
        return run_id

    @contextmanager
    def span(self, run_id: str, kind: str, name: str, *, parent: Span | None = None, input=None) -> Iterator[Span]:
        """Times the block. An exception is recorded on the span and then re-raised."""
        sp = Span(run_id, kind, name, parent, input)
        started_at, t0 = now_iso(), time.perf_counter()
        self._mirror("start_span", sp)
        try:
            yield sp
        except Exception as err:
            sp.error = f"{type(err).__name__}: {err}"
            raise
        finally:
            self._write(sp, started_at, (time.perf_counter() - t0) * 1000)
            self._mirror("end_span", sp)

    def _write(self, sp: Span, started_at: str, latency_ms: float) -> None:
        u = sp.usage or Usage()
        cur = self.db.execute(
            """INSERT INTO spans (run_id, parent_id, kind, name, started_at, latency_ms, input_tokens, output_tokens,
                 cache_read_tokens, cache_write_tokens, input, output, error)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sp.run_id, sp.parent.id if sp.parent else None, sp.kind, sp.name, started_at, round(latency_ms),
             u.input if sp.usage else None, u.output if sp.usage else None,
             u.cache_read if sp.usage else None, u.cache_write if sp.usage else None,
             _json(sp.input), _json(sp.output), sp.error),
        )
        sp.id = cur.lastrowid

    def end_run(self, run_id: str, *, stop_reason: str, turns: int, usage: Usage, latency_ms: float) -> None:
        self.db.execute(
            """UPDATE runs SET ended_at = ?, stop_reason = ?, turns = ?, input_tokens = ?, output_tokens = ?,
                 cache_read_tokens = ?, cache_write_tokens = ?, latency_ms = ? WHERE id = ?""",
            (now_iso(), stop_reason, turns, usage.input, usage.output, usage.cache_read, usage.cache_write,
             round(latency_ms), run_id),
        )
        self._mirror("end_run", run_id, stop_reason, turns)

    def score(self, run_id: str, name: str, value: float, comment: str = "") -> None:
        """Attach an eval result to the run. ponytail: only the mirror stores scores; the report prints them anyway."""
        self._mirror("score", run_id, name, value, comment)

    def flush(self) -> None:
        self._mirror("flush")

    def _mirror(self, method: str, *args) -> None:
        """A broken tracing tool must never break the agent: warn once, switch the mirror off, go on with SQLite."""
        if self.mirror is None:
            return
        try:
            getattr(self.mirror, method)(*args)
        except Exception as err:  # noqa: BLE001
            logging.warning("trace mirror switched off, %s failed: %s: %s", method, type(err).__name__, err)
            self.mirror = None
