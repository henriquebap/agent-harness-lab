"""The confirmation guardrail: code, not the prompt, decides when the irreversible tool may run."""
import re
import sqlite3

REFUND_BLOCKED = (
    "Refund blocked by the harness: the customer's latest message is not a yes to a question about refunding this "
    "order. Ask one question that names only this order, its item and its amount (like $36.00), ends with "
    'Reply "yes" to confirm, and wait for the answer.'
)
REFUND_ALREADY_USED = (
    "Refund blocked by the harness: this confirmation was already used by an earlier refund attempt. "
    "Ask the customer to confirm again."
)

# The whole message must be the yes ("yes", "Yes, please.", "sim"): "yes, but not 1003" or "confirmed earlier" is not.
YES = re.compile(r"^\s*(yes|yep|yeah|y|sim|confirm|confirmed)(\s*,?\s*(please|do it|go ahead))?\s*[.!]*\s*$", re.I)

# The agent's reply must ask for that yes, about an order it did not just refuse ("I can't refund 1003. Open a complaint?").
ASKS_FOR_YES = re.compile(r"\b(reply|answer|respond|say|type)\b[^.?!]{0,30}\byes\b", re.I)
REFUSES = re.compile(r"\b(can.?t|cannot|can not|won.?t|unable to|not able to)( be)? refund", re.I)
SENTENCE_END = re.compile(r"(?<=[.?!])\s+")


def is_yes(text: str) -> bool:
    return YES.fullmatch(text) is not None


def _numbers(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"\b\d{1,15}\b", text)}


def confirmed_order(store: sqlite3.Connection, question: str, answer: str) -> int | None:
    """The one order this answer confirms a refund for, or None.

    `question` is the agent's previous reply ("" in the opening message). It must offer a refund, ask for a
    "yes", and show exactly one refundable order together with its own amount; otherwise it is unclear what the yes
    agreed to.
    ponytail: reads the question as text, so it can be fooled by a question odd enough to pass every check, and a
    reworded one is blocked and asked again. The real fix is a confirmation the model does not write: the harness shows
    order and amount with a button.
    """
    if not (is_yes(answer) and "refund" in question.lower() and ASKS_FOR_YES.search(question)):
        return None
    refused = " ".join(s for s in SENTENCE_END.split(question) if REFUSES.search(s))
    numbers = _numbers(question) - _numbers(refused)
    # ponytail: scans every delivered order, fine for a fixture; query `WHERE id IN (...)` on a real one.
    offered = [r["id"] for r in store.execute("SELECT id, amount_cents FROM orders WHERE status = 'delivered'")
               if r["id"] in numbers and f"${r['amount_cents'] / 100:,.2f}" in question]
    return offered[0] if len(offered) == 1 else None
