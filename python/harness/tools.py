"""The agent's four tools, backed by the SQLite fixtures."""
import json
import sqlite3
from dataclasses import dataclass
from typing import TypeGuard

from .memory import CUSTOMER_ID, recall
from .shared import read_shared

STORE_SQL = read_shared("fixtures/store.sql")
MEMORY_SQL = read_shared("fixtures/memory.sql")


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool


def open_store(memory_path: str = ":memory:") -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")  # fresh copy per session: golden cases never share state
    db.row_factory = sqlite3.Row
    db.execute("ATTACH ? AS memory", (memory_path,))  # the chat passes a file here, so memory survives the session
    db.executescript(STORE_SQL)
    db.executescript(MEMORY_SQL)
    return db


def refunded_orders(store: sqlite3.Connection) -> set[int]:
    return {r["order_id"] for r in store.execute("SELECT order_id FROM refunds")}


def ok(value) -> ToolResult:
    return ToolResult(json.dumps(value, separators=(",", ":")), False)


def fail(message: str) -> ToolResult:
    return ToolResult(message, True)


def _is_int(v) -> bool:  # bounded so a huge id can't overflow SQLite's 64-bit integer
    return isinstance(v, int) and not isinstance(v, bool) and abs(v) <= 2**53 - 1


def _is_customer_id(v) -> TypeGuard[str]:
    return isinstance(v, str) and CUSTOMER_ID.fullmatch(v) is not None


def get_order(store, args: dict) -> ToolResult:
    order_id = args.get("order_id")
    if not _is_int(order_id):
        return fail("order_id must be an integer, e.g. 1003.")
    row = store.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    return ok(dict(row)) if row else fail(f"Order {order_id} not found.")


def list_complaints(store, args: dict) -> ToolResult:
    customer_id = args.get("customer_id")
    if not _is_customer_id(customer_id):
        return fail("customer_id must look like C-101.")
    rows = store.execute(
        "SELECT id, order_id, text, status, created_at FROM complaints WHERE customer_id = ? ORDER BY created_at DESC",
        (customer_id,),
    ).fetchall()
    return ok([dict(r) for r in rows])


def recall_conversations(store, args: dict) -> ToolResult:
    customer_id = args.get("customer_id")
    if not _is_customer_id(customer_id):
        return fail("customer_id must look like C-101.")
    return ok(recall(store, customer_id))


def refund(store, args: dict) -> ToolResult:
    order_id, reason = args.get("order_id"), args.get("reason")
    if not _is_int(order_id):
        return fail("order_id must be an integer, e.g. 1003.")
    if not isinstance(reason, str) or not reason.strip():
        return fail("reason is required.")
    order = store.execute("SELECT amount_cents, status FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order:
        return fail(f"Order {order_id} not found.")
    if order["status"] != "delivered":
        return fail(f"Order {order_id} is {order['status']}; only delivered orders can be refunded.")
    with store:  # one transaction: refund row and order status change together or not at all
        cur = store.execute(
            "INSERT INTO refunds (order_id, amount_cents, reason) VALUES (?, ?, ?)",
            (order_id, order["amount_cents"], reason),
        )
        store.execute("UPDATE orders SET status = 'refunded' WHERE id = ?", (order_id,))
    return ok({"refund_id": cur.lastrowid, "order_id": order_id, "amount_cents": order["amount_cents"]})


TOOLS = {
    "get_order": get_order,
    "list_complaints": list_complaints,
    "recall_conversations": recall_conversations,
    "refund": refund,
}


def run_tool(store, name: str, args) -> ToolResult:
    fn = TOOLS.get(name)
    if fn is None:
        return fail(f"Unknown tool {name}.")
    try:
        return fn(store, args if isinstance(args, dict) else {})
    except Exception as err:  # noqa: BLE001 - goes back to the model and into the trace
        return fail(f"Tool {name} failed: {type(err).__name__}: {err}")
