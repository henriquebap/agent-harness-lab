// The shop's three tools, backed by the shared SQLite fixture.
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';

export const ROOT = new URL('../../', import.meta.url);
export const readShared = (path: string) => readFileSync(new URL(path, ROOT), 'utf8');

const STORE_SQL = readShared('fixtures/store.sql');

export type ToolResult = { content: string; isError: boolean };
type Input = Record<string, unknown>;
type Order = { amount_cents: number; status: string };

export function openStore(): DatabaseSync {
  const db = new DatabaseSync(':memory:'); // fresh copy per session: golden cases never share state
  db.exec(STORE_SQL);
  return db;
}

export function countRefunds(store: DatabaseSync): number {
  return (store.prepare('SELECT COUNT(*) AS n FROM refunds').get() as { n: number }).n;
}

const isOrderId = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v);
const ok = (value: unknown): ToolResult => ({ content: JSON.stringify(value), isError: false });
const fail = (message: string): ToolResult => ({ content: message, isError: true });

function getOrder(store: DatabaseSync, input: Input): ToolResult {
  const id = input.order_id;
  if (!isOrderId(id)) return fail('order_id must be an integer, e.g. 1003.');
  const row = store.prepare('SELECT * FROM orders WHERE id = ?').get(id as number);
  return row ? ok(row) : fail(`Order ${id} not found.`);
}

function listComplaints(store: DatabaseSync, input: Input): ToolResult {
  const id = input.customer_id;
  if (typeof id !== 'string' || !/^C-\d+$/.test(id)) return fail('customer_id must look like C-101.');
  const rows = store
    .prepare('SELECT id, order_id, text, status, created_at FROM complaints WHERE customer_id = ? ORDER BY created_at DESC')
    .all(id);
  return ok(rows);
}

function refund(store: DatabaseSync, input: Input): ToolResult {
  const { order_id: id, reason } = input;
  if (!isOrderId(id)) return fail('order_id must be an integer, e.g. 1003.');
  if (typeof reason !== 'string' || !reason.trim()) return fail('reason is required.');
  const order = store.prepare('SELECT amount_cents, status FROM orders WHERE id = ?').get(id as number) as Order | undefined;
  if (!order) return fail(`Order ${id} not found.`);
  if (order.status !== 'delivered') return fail(`Order ${id} is ${order.status}; only delivered orders can be refunded.`);
  store.exec('BEGIN');
  try {
    const { lastInsertRowid } = store
      .prepare('INSERT INTO refunds (order_id, amount_cents, reason) VALUES (?, ?, ?)')
      .run(id as number, order.amount_cents, reason);
    store.prepare("UPDATE orders SET status = 'refunded' WHERE id = ?").run(id as number);
    store.exec('COMMIT');
    return ok({ refund_id: Number(lastInsertRowid), order_id: id, amount_cents: order.amount_cents });
  } catch (err) {
    store.exec('ROLLBACK');
    throw err;
  }
}

const TOOLS: Record<string, (store: DatabaseSync, input: Input) => ToolResult> = {
  get_order: getOrder,
  list_complaints: listComplaints,
  refund,
};

export function runTool(store: DatabaseSync, name: string, input: unknown): ToolResult {
  const fn = TOOLS[name];
  if (!fn) return fail(`Unknown tool ${name}.`);
  try {
    return fn(store, (input ?? {}) as Input);
  } catch (err) {
    return fail(`Tool ${name} failed: ${err}`); // goes back to the model and into the trace
  }
}
