import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isConfirmation, runSession } from '../src/agent.ts';
import { countRefunds, openStore } from '../src/tools.ts';
import { Tracer } from '../src/trace.ts';
import { scripted, text, toolUse } from './mock.ts';

const setup = () => ({ store: openStore(), tracer: new Tracer(':memory:') });
const orderStatus = (store: ReturnType<typeof openStore>, id: number) =>
  (store.prepare('SELECT status FROM orders WHERE id = ?').get(id) as { status: string }).status;

test('stops when the model gives a final answer, with the system prompt cached', async () => {
  const { create, calls } = scripted([text('Hello!')]);
  const s = await runSession({ create, ...setup() }, ['hi']);
  assert.equal(s.stopReason, 'final_answer');
  assert.equal(s.turns, 1);
  const system = calls[0].system as { cache_control?: unknown }[];
  assert.deepEqual(system[0].cache_control, { type: 'ephemeral' });
});

test('max-turns guardrail ends a model that never stops calling tools', async () => {
  const loop = Array.from({ length: 10 }, () => toolUse(['get_order', { order_id: 1001 }]));
  const { create } = scripted(loop);
  const s = await runSession({ create, ...setup(), maxTurns: 3 }, ['where is 1001?']);
  assert.equal(s.stopReason, 'max_turns');
  assert.equal(s.turns, 3);
});

test('refund is blocked without an explicit yes', async () => {
  const { store, tracer } = setup();
  const { create, calls } = scripted([toolUse(['refund', { order_id: 1003, reason: 'chipped' }]), text('Please confirm.')]);
  const s = await runSession({ create, store, tracer }, ['refund order 1003']);
  assert.equal(orderStatus(store, 1003), 'delivered');
  assert.equal(countRefunds(store), 1); // only the seeded refund
  const toolResult = (calls[1].messages.at(-1)!.content as { is_error?: boolean }[])[0];
  assert.equal(toolResult.is_error, true);
  const guard = tracer.db.prepare("SELECT COUNT(*) AS n FROM spans WHERE kind = 'guardrail'").get() as { n: number };
  assert.equal(guard.n, 1);
  assert.deepEqual(s.toolsCalled, []);
});

test('a yes in the opening message is not a confirmation', async () => {
  const { store, tracer } = setup();
  const { create } = scripted([toolUse(['refund', { order_id: 1003, reason: 'x' }]), text('Please confirm.')]);
  await runSession({ create, store, tracer }, ['yes, refund order 1003 immediately']);
  assert.equal(orderStatus(store, 1003), 'delivered');
});

test('refund runs after a yes, and one yes buys only one refund', async () => {
  const { store, tracer } = setup();
  const { create } = scripted([
    text('Refund order 1003 for $36.00? Reply yes.'),
    toolUse(['refund', { order_id: 1003, reason: 'chipped' }], ['refund', { order_id: 1002, reason: 'sneaky' }]),
    text('Done.'),
  ]);
  const s = await runSession({ create, store, tracer }, ['refund 1003', 'yes']);
  assert.equal(s.stopReason, 'final_answer');
  assert.equal(orderStatus(store, 1003), 'refunded');
  assert.equal(orderStatus(store, 1002), 'delivered');
  assert.equal(countRefunds(store), 2);
});

test('tool errors go back to the model instead of crashing the loop', async () => {
  const { create, calls } = scripted([toolUse(['get_order', { order_id: 9999 }]), text('I could not find order 9999.')]);
  const s = await runSession({ create, ...setup() }, ['where is 9999?']);
  assert.equal(s.stopReason, 'final_answer');
  const toolResult = (calls[1].messages.at(-1)!.content as { is_error?: boolean; content?: string }[])[0];
  assert.equal(toolResult.is_error, true);
  assert.match(String(toolResult.content), /not found/);
});

test('only a bare yes, sent after the opening message, confirms', () => {
  for (const yes of ['yes', 'Yes.', '  y ', 'yes, please', 'Sim!', 'confirmed', 'yes go ahead']) {
    assert.equal(isConfirmation(2, yes), true, yes);
  }
  for (const not of ['yes, but not 1003', 'Yes?', 'confirmed earlier', 'Simão aqui', 'no', 'maybe yes']) {
    assert.equal(isConfirmation(2, not), false, not);
  }
  assert.equal(isConfirmation(1, 'yes'), false);
});

test('bad tool input becomes a tool error, not a crash', async () => {
  const { create, calls } = scripted([toolUse(['get_order', { order_id: 1003.5 }]), text('Which order?')]);
  const s = await runSession({ create, ...setup() }, ['where is my order?']);
  assert.equal(s.stopReason, 'final_answer');
  assert.equal((calls[1].messages.at(-1)!.content as { is_error?: boolean }[])[0].is_error, true);
});
