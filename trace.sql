-- Trace schema shared by ts/ and python/. One run = one session (a golden case or a chat).
-- Spans form a tree: tool and guardrail spans point at the model call that requested them.
CREATE TABLE IF NOT EXISTS runs (
  id                 TEXT PRIMARY KEY,
  version            TEXT NOT NULL,   -- hash of prompt/system.md + prompt/tools.json
  case_id            TEXT,            -- golden case id, NULL for chat
  model              TEXT NOT NULL,
  started_at         TEXT NOT NULL,
  ended_at           TEXT,
  stop_reason        TEXT,            -- final_answer | max_turns | model_<stop_reason> | error
  turns              INTEGER,         -- model calls in the run
  input_tokens       INTEGER,
  output_tokens      INTEGER,
  cache_read_tokens  INTEGER,
  cache_write_tokens INTEGER,
  latency_ms         INTEGER
);

CREATE TABLE IF NOT EXISTS spans (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id             TEXT    NOT NULL REFERENCES runs(id),
  parent_id          INTEGER REFERENCES spans(id),
  kind               TEXT    NOT NULL CHECK (kind IN ('model', 'tool', 'guardrail')),
  name               TEXT    NOT NULL,
  started_at         TEXT    NOT NULL,
  latency_ms         INTEGER NOT NULL,
  input_tokens       INTEGER,
  output_tokens      INTEGER,
  cache_read_tokens  INTEGER,
  cache_write_tokens INTEGER,
  input              TEXT,            -- JSON
  output             TEXT,            -- JSON
  error              TEXT
);
