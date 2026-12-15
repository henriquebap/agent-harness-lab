"""Episodic memory: one row per past conversation, written by the harness and read by the agent through a tool."""
import json
import re
import sqlite3

from .trace import now_iso

RECALL_LIMIT = 5
CUSTOMER_ID = re.compile(r"C-\d+")


def recall(store: sqlite3.Connection, customer_id: str) -> list[dict]:
    # ponytail: "newest 5 of this customer" is a plain SQL query. When a customer has more history than fits in the
    # prompt, this is where RAG goes: keep the customer_id/date filter, then rank what is left by embedding similarity.
    rows = store.execute(
        "SELECT happened_at, customer_said, outcome FROM memory.episodes WHERE customer_id = ? "
        "ORDER BY happened_at DESC LIMIT ?",
        (customer_id, RECALL_LIMIT),
    )
    return [dict(r) for r in rows]


def customer_of(messages: list) -> str | None:
    """The one customer this conversation was about: the id they typed, or the owner of the order they asked about.

    More than one ("I'm C-101, where is 1003?", an order of C-102) means "unknown", and nothing is saved.
    ponytail: no login here, so anyone can still claim an id. In a real shop it comes from the authenticated session.
    """
    ids: set[str] = set()
    for m in messages:
        if isinstance(m["content"], str):
            ids.update(CUSTOMER_ID.findall(m["content"].upper()) if m["role"] == "user" else [])
            continue
        for block in m["content"]:
            if block["type"] == "tool_result" and not block.get("is_error"):
                result = json.loads(block["content"])
                if isinstance(result, dict) and "customer_id" in result:
                    ids.add(result["customer_id"])
    return ids.pop() if len(ids) == 1 else None


def remember(store: sqlite3.Connection, messages: list, outcome: str) -> bool:
    """Save the conversation as one episode. Plain code, no LLM: nothing here can be hallucinated."""
    customer_id = customer_of(messages)
    if customer_id is None:
        return False
    said = "\n".join(m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], str))
    with store:
        store.execute(
            "INSERT INTO memory.episodes (customer_id, happened_at, customer_said, outcome) VALUES (?, ?, ?, ?)",
            (customer_id, now_iso(), said, outcome),
        )
    return True
