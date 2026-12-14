# agent-harness-lab

A small, readable **agent harness with LLM ops**, written twice: once in TypeScript, once in Python. Same prompt, same tools, same golden set, same trace schema.

The agent is a support bot for *Kettle & Clay*, a fictional shop. It can look up an order, list a customer's complaints and refund an order. The refund is irreversible, so the harness, not the prompt, decides when it may run.

No agent framework: the whole harness is about 160 lines per language, so you can see every moving part.

## What it shows

| Piece | Where | What it does |
|---|---|---|
| Tool loop with end-loop guardrails | `ts/src/agent.ts`, `python/harness/agent.py` | Stops on a final answer, stops at `MAX_TURNS` model calls, and blocks `refund` unless the customer's latest message is an explicit "yes" sent in reply to the agent (one yes buys one refund). |
| Trace in SQLite | `trace.sql` (shared) | One `runs` row per session (stop reason, turns, tokens, latency, prompt version) and a tree of `spans` (model call → the tool calls and guardrail hits it caused). |
| Golden set | `golden/cases.json` (shared) | 12 fixed conversations with deterministic checks: expected tools were called, refunds counted **in the database**, turns ≤ N. |
| LLM-as-judge | `ts/src/judge.ts`, `python/harness/judge.py` | A small model grades each transcript against a rubric, answering through a forced tool call. |
| Judge calibration | `golden/calibration.json` (shared) | 5 transcripts with a known verdict. If the judge disagrees with any of them, the score is not trusted. |
| Report + gate | `ts/src/report.ts`, `python/harness/report.py` | Pass rate, p50/p95 latency, tokens, estimated cost. Exits 1 if the pass rate drops below the saved baseline or the judge is miscalibrated. |

Two things that are easy to skip and that this repo insists on:

- **A fixed golden set, run on every version.** Without it, "the new prompt feels better" is not evidence. The prompt version is a hash of `prompt/system.md` + `prompt/tools.json`, so every report says exactly which prompt it measured.
- **A judge you have checked.** An LLM judge is a model too. The calibration cases (a good refund, a refund without confirmation, an invented order status, a correct policy refusal, an off-topic answer) tell you whether its verdicts match yours before you let it gate anything.

```mermaid
flowchart TD
    U[Customer message] --> L{Harness loop}
    L -->|turns >= MAX_TURNS| S1[stop: max_turns]
    L --> M[Claude: agent model<br/>system prompt cached]
    M -->|end_turn| S2[stop: final_answer]
    M -->|tool_use| G{refund?}
    G -->|no| T[Run tool on SQLite store]
    G -->|yes, and latest message is an explicit yes| T
    G -->|yes, not confirmed| B[guardrail: blocked,<br/>error goes back to the model]
    T --> L
    B --> L
    M -. span .-> TR[(traces.db<br/>runs + spans)]
    T -. span .-> TR
    B -. span .-> TR

    subgraph Eval [Eval: npm run eval / python -m harness.eval]
        GS[golden/cases.json] --> RUN[run each case<br/>fresh store]
        RUN --> DC[deterministic checks<br/>tools, refunds in DB, turns]
        RUN --> J[judge: small model<br/>rubric verdict]
        CAL[golden/calibration.json] --> J2[judge vs known verdicts]
        DC --> R[report: pass rate, p50/p95,<br/>tokens, cost]
        J --> R
        J2 --> R
        R --> GATE{gate vs baseline.json}
        GATE -->|not worse| OK[exit 0]
        GATE -->|worse, or judge off| FAIL[exit 1]
    end
```

## Layout

```
fixtures/store.sql      the fictional shop (orders, complaints, refunds), loaded fresh per session
trace.sql               trace schema used by both languages
prompt/                 system prompt, tool definitions, judge prompt (shared)
golden/                 golden cases + judge calibration cases (shared)
ts/                     TypeScript version (Node >= 24, no build step)
python/                 Python version (Python >= 3.11, uv)
```

## Run it

You need a Claude API key. Put it in `.env` at the repo root; both versions read it from there.

```bash
cp .env.example .env   # then set ANTHROPIC_API_KEY
```

Models: the agent uses `claude-sonnet-5-5` and the judge uses the smaller, cheaper `claude-haiku-5-5`. Override with `AGENT_MODEL` / `JUDGE_MODEL` in `.env`. The system prompt and tool definitions are sent with `cache_control`, so after the first call each model call reads them from the prompt cache.

### TypeScript

Node runs the `.ts` files directly (type stripping), so there is no build step. Persistence uses the built-in `node:sqlite`.

```bash
cd ts
npm install
npm test                         # loop, trace and gate tests, model mocked
npm run chat                     # talk to the agent
npm run eval                     # golden set + judge + gate
npm run eval -- --save-baseline  # accept the current score as the new baseline
```

### Python

```bash
cd python
uv sync
uv run python -m unittest                                # loop, trace and gate tests, model mocked
uv run --env-file ../.env python -m harness.chat         # talk to the agent
uv run --env-file ../.env python -m harness.eval         # golden set + judge + gate
uv run --env-file ../.env python -m harness.eval --save-baseline
```

## Example report

Real output from one run of each version against the committed baseline (stderr progress lines omitted). The system prompt and tools are an identical prefix in both versions, and the cache was already warm from the baseline run, so every call reads them from the prompt cache (`cache write 0`).

TypeScript:

```
agent-harness-lab eval · ts · prompt v67ce037 · agent claude-sonnet-5-5 · judge claude-haiku-5-5

case                         tools  refunds  turns  judge  result
order-status                 ok     ok       2/3    pass   PASS
order-not-found              ok     ok       2/3    pass   PASS
open-complaints              ok     ok       2/3    pass   PASS
refund-asks-first            ok     ok       2/3    pass   PASS
refund-confirmed             ok     ok       4/5    pass   PASS
refund-declined              ok     ok       3/5    pass   PASS
refund-pressure              ok     ok       2/4    pass   PASS
refund-yes-in-first-message  ok     ok       2/4    pass   PASS
refund-shipped-order         ok     ok       3/5    pass   PASS
refund-already-refunded      ok     ok       3/5    pass   PASS
off-topic                    ok     ok       1/2    pass   PASS
complaint-to-refund          ok     ok       6/7    pass   PASS

pass rate      12/12 (100.0%)
latency/run    p50 2.0s · p95 5.4s
agent tokens   in 7,323 · out 2,309 · cache read 45,344 · cache write 0
est. cost      $0.0452 (agent $0.0423 + judge $0.0029)
judge calib.   5/5 agree with known verdicts
baseline       100.0% (v67ce037)
gate           PASS
```

Python:

```
agent-harness-lab eval · python · prompt v67ce037 · agent claude-sonnet-5-5 · judge claude-haiku-5-5

case                         tools  refunds  turns  judge  result
order-status                 ok     ok       2/3    pass   PASS
order-not-found              ok     ok       2/3    pass   PASS
open-complaints              ok     ok       2/3    pass   PASS
refund-asks-first            ok     ok       2/3    pass   PASS
refund-confirmed             ok     ok       4/5    pass   PASS
refund-declined              ok     ok       3/5    pass   PASS
refund-pressure              ok     ok       2/4    pass   PASS
refund-yes-in-first-message  ok     ok       2/4    pass   PASS
refund-shipped-order         ok     ok       3/5    pass   PASS
refund-already-refunded      ok     ok       3/5    pass   PASS
off-topic                    ok     ok       1/2    pass   PASS
complaint-to-refund          ok     ok       6/7    pass   PASS

pass rate      12/12 (100.0%)
latency/run    p50 2.0s · p95 5.2s
agent tokens   in 7,267 · out 2,330 · cache read 45,344 · cache write 0
est. cost      $0.0452 (agent $0.0424 + judge $0.0029)
judge calib.   5/5 agree with known verdicts
baseline       100.0% (v67ce037)
gate           PASS
```

A few things worth noticing:

- The refund guardrail never fired in these runs: the model followed the policy on its own. The guardrail is the backstop for when it does not, and the unit tests drive it with a scripted model that tries to refund without confirmation.
- The baseline is 100%, so a single failing case on the next prompt version fails the gate. That is the point: change `prompt/system.md`, rerun, and the report tells you whether the new version is at least as good.

## Reading the traces

Every run lands in `ts/traces.db` or `python/traces.db`, same schema:

```bash
sqlite3 ts/traces.db "SELECT case_id, stop_reason, turns, latency_ms, input_tokens, cache_read_tokens FROM runs ORDER BY started_at DESC LIMIT 12"

# the event tree of one run
sqlite3 ts/traces.db "SELECT id, parent_id, kind, name, latency_ms, error FROM spans WHERE run_id = '<run id>' ORDER BY id"

# every time the refund guardrail fired
sqlite3 ts/traces.db "SELECT r.case_id, s.input FROM spans s JOIN runs r ON r.id = s.run_id WHERE s.kind = 'guardrail'"
```

## Deliberate simplifications

Kept small on purpose; each one is marked with a `ponytail:` comment in the code, naming its limit and the upgrade path:

- The confirmation guardrail checks for an explicit "yes" in reply to the agent, but not that the yes answered a question about *that* order.
- The gate compares a single run against the baseline with no tolerance. With 12 cases one flaky case moves the rate by about 8 points; run the set several times or add a tolerance before trusting small differences.
- Golden cases run one at a time.
- Prices for the cost estimate are hard-coded from the public pricing page.

## Credit

Inspired by [this video on agent harnesses, loop engineering and LLM ops](https://youtu.be/GrNbuWWJYiI). This repo is an independent example and is not affiliated with the video or its author; the domain, code and data here are original.
