import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runSession } from '../src/agent.ts';
import { openStore } from '../src/tools.ts';
import { Tracer } from '../src/trace.ts';
import { scripted, text, toolUse } from './mock.ts';

test('a run records stop reason, turns, tokens and a span tree', async () => {
  const tracer = new Tracer(':memory:');
  const { create } = scripted([toolUse(['get_order', { order_id: 1001 }]), text('It shipped.')]);
  const s = await runSession({ create, store: openStore(), tracer, caseId: 'demo' }, ['where is 1001?']);

  const run = tracer.db.prepare('SELECT * FROM runs WHERE id = ?').get(s.runId) as Record<string, unknown>;
  assert.equal(run.case_id, 'demo');
  assert.equal(run.stop_reason, 'final_answer');
  assert.equal(run.turns, 2);
  assert.equal(run.input_tokens, 20);
  assert.equal(run.output_tokens, 10);
  assert.equal(run.cache_read_tokens, 200);
  assert.match(String(run.version), /^v[0-9a-f]{7}$/);

  const spans = tracer.db.prepare('SELECT id, parent_id, kind, name, output FROM spans ORDER BY id').all() as Record<string, unknown>[];
  assert.deepEqual(spans.map((x) => x.kind), ['model', 'tool', 'model']);
  assert.equal(spans[1].parent_id, spans[0].id);
  assert.equal(spans[1].name, 'get_order');
  assert.match(String(spans[1].output), /Ceramic pour-over kettle/);
});
