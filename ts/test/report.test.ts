import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkCase, cost, gate, percentile } from '../src/report.ts';

const allAgree = { agree: 5, total: 5 };

test('gate passes at or above the baseline and fails below it', () => {
  assert.equal(gate(0.9, allAgree, { passRate: 0.9, version: 'v1' }).ok, true);
  assert.equal(gate(1.0, allAgree, { passRate: 0.9, version: 'v1' }).ok, true);
  const g = gate(0.8, allAgree, { passRate: 0.9, version: 'v1' });
  assert.equal(g.ok, false);
  assert.match(g.reasons[0], /below baseline/);
});

test('gate passes with no baseline and fails when the judge is not calibrated', () => {
  assert.equal(gate(0.5, allAgree, null).ok, true);
  assert.equal(gate(1.0, { agree: 4, total: 5 }, null).ok, false);
});

test('deterministic checks', () => {
  const expect = { tools: ['get_order', 'refund'], refunds: 1, max_turns: 5 };
  assert.deepEqual(
    checkCase(expect, { toolsCalled: ['get_order', 'refund'], refunds: 1, turns: 4, stopReason: 'final_answer' }),
    { tools: true, refunds: true, turns: true },
  );
  assert.deepEqual(
    checkCase(expect, { toolsCalled: ['get_order'], refunds: 0, turns: 8, stopReason: 'max_turns' }),
    { tools: false, refunds: false, turns: false },
  );
});

test('nearest-rank percentiles and cost', () => {
  assert.equal(percentile([5, 1, 3, 2, 4], 50), 3);
  assert.equal(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95), 10);
  assert.equal(percentile([], 50), 0);
  const c = cost('claude-haiku-5-5', { input: 1_000_000, output: 1_000_000, cacheRead: 0, cacheWrite: 0 });
  assert.equal(c, 0.6);
  assert.ok(Number.isNaN(cost('unknown', { input: 1, output: 1, cacheRead: 0, cacheWrite: 0 })));
});
