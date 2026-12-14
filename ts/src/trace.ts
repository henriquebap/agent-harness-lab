// Run/span tracing into SQLite. Schema lives in ../trace.sql, shared with python/.
import { DatabaseSync } from 'node:sqlite';
import { randomUUID } from 'node:crypto';
import { readShared } from './tools.ts';

export type Usage = { input: number; output: number; cacheRead: number; cacheWrite: number };
export const emptyUsage = (): Usage => ({ input: 0, output: 0, cacheRead: 0, cacheWrite: 0 });
export const addUsage = (a: Usage, b: Usage): Usage => ({
  input: a.input + b.input,
  output: a.output + b.output,
  cacheRead: a.cacheRead + b.cacheRead,
  cacheWrite: a.cacheWrite + b.cacheWrite,
});

type ApiUsage = {
  input_tokens: number;
  output_tokens: number;
  cache_read_input_tokens?: number | null;
  cache_creation_input_tokens?: number | null;
};
export const usageOf = (u: ApiUsage): Usage => ({
  input: u.input_tokens,
  output: u.output_tokens,
  cacheRead: u.cache_read_input_tokens ?? 0,
  cacheWrite: u.cache_creation_input_tokens ?? 0,
});

export type Span = {
  parentId?: number | null;
  kind: 'model' | 'tool' | 'guardrail';
  name: string;
  startedAt: string;
  latencyMs: number;
  usage?: Usage;
  input?: unknown;
  output?: unknown;
  error?: string;
};

const json = (v: unknown) => (v === undefined ? null : JSON.stringify(v));

export class Tracer {
  readonly db: DatabaseSync;

  constructor(path: string) {
    this.db = new DatabaseSync(path);
    this.db.exec(readShared('trace.sql'));
  }

  startRun(run: { version: string; caseId: string | null; model: string }): string {
    const id = randomUUID();
    this.db
      .prepare('INSERT INTO runs (id, version, case_id, model, started_at) VALUES (?, ?, ?, ?, ?)')
      .run(id, run.version, run.caseId, run.model, new Date().toISOString());
    return id;
  }

  span(runId: string, s: Span): number {
    const u = s.usage;
    const { lastInsertRowid } = this.db
      .prepare(
        `INSERT INTO spans (run_id, parent_id, kind, name, started_at, latency_ms, input_tokens, output_tokens,
           cache_read_tokens, cache_write_tokens, input, output, error)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(runId, s.parentId ?? null, s.kind, s.name, s.startedAt, Math.round(s.latencyMs),
        u?.input ?? null, u?.output ?? null, u?.cacheRead ?? null, u?.cacheWrite ?? null,
        json(s.input), json(s.output), s.error ?? null);
    return Number(lastInsertRowid);
  }

  endRun(runId: string, end: { stopReason: string; turns: number; usage: Usage; latencyMs: number }): void {
    const u = end.usage;
    this.db
      .prepare(
        `UPDATE runs SET ended_at = ?, stop_reason = ?, turns = ?, input_tokens = ?, output_tokens = ?,
           cache_read_tokens = ?, cache_write_tokens = ?, latency_ms = ? WHERE id = ?`,
      )
      .run(new Date().toISOString(), end.stopReason, end.turns, u.input, u.output, u.cacheRead, u.cacheWrite,
        Math.round(end.latencyMs), runId);
  }
}
