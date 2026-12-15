-- Episodic memory: what happened in past conversations, with a timestamp. It lives in its own attached database
-- ("memory"), so the chat can keep it on disk while the shop itself stays a fresh in-memory copy.
CREATE TABLE IF NOT EXISTS memory.episodes (
  id            INTEGER PRIMARY KEY,
  customer_id   TEXT NOT NULL,
  happened_at   TEXT NOT NULL,
  customer_said TEXT NOT NULL,
  outcome       TEXT NOT NULL   -- the agent's last reply
);
CREATE INDEX IF NOT EXISTS memory.episodes_by_customer ON episodes (customer_id, happened_at);

-- Fictional history, seeded once.
INSERT INTO memory.episodes (customer_id, happened_at, customer_said, outcome)
SELECT * FROM (VALUES
  ('C-102', '2026-12-02T10:15:00+00:00',
   'One mug from order 1003 has a chipped rim. Can I get a refund?' || char(10) || 'Let me think about it.',
   'No problem. Order 1003 was not refunded. Write to us again if you decide to go ahead.'),
  ('C-103', '2026-12-08T16:40:00+00:00',
   'Can I return the cast iron skillet from order 1004? I bought the wrong size.',
   'Order 1004 has shipped but is not delivered yet, so it cannot be refunded now. Please ask again after it arrives.')
) WHERE NOT EXISTS (SELECT 1 FROM memory.episodes);
