"""Runs the golden set + judge calibration, prints the report, exits 1 when the gate fails.

Usage: uv run --env-file ../.env python -m harness.eval [--save-baseline]
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from anthropic import AsyncAnthropic

from .agent import AGENT_MODEL, PROMPT_VERSION, run_session
from .judge import JUDGE_MODEL, Verdict, judge, render_transcript
from .report import CaseResult, check_case, format_report, gate
from .tools import count_refunds, open_store, read_shared
from .trace import Tracer, Usage

HERE = Path(__file__).resolve().parents[1]
BASELINE = HERE / "baseline.json"


async def safe_judge(create, rubric: str, transcript: str) -> Verdict:
    try:
        return await judge(create, rubric, transcript)
    except Exception as err:  # noqa: BLE001 - a broken judge call fails the case, visibly
        return Verdict("error", f"judge error: {type(err).__name__}: {err}", Usage())


async def main() -> int:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is missing: copy .env.example to .env at the repo root and fill it in.", file=sys.stderr)
        return 2
    create = AsyncAnthropic().messages.create
    tracer = Tracer(str(HERE / "traces.db"))
    cases = json.loads(read_shared("golden/cases.json"))
    calibration_cases = json.loads(read_shared("golden/calibration.json"))

    # ponytail: cases run one at a time; parallelize with asyncio.gather + a semaphore if the golden set grows.
    agent_usage, judge_usage, results = Usage(), Usage(), []
    for c in cases:
        print(f"running {c['id']}", file=sys.stderr)
        store = open_store()
        before = count_refunds(store)
        s = await run_session(c["turns"], create=create, store=store, tracer=tracer, case_id=c["id"])
        checks = check_case(c["expect"], s.tools_called, count_refunds(store) - before, s.turns, s.stop_reason)
        v = await safe_judge(create, c["rubric"], render_transcript(s.messages))
        agent_usage, judge_usage = agent_usage + s.usage, judge_usage + v.usage
        results.append(CaseResult(c["id"], checks, s.turns, c["expect"]["max_turns"], v.verdict,
                                  s.error or v.reason, s.latency_ms))

    agree = 0
    for c in calibration_cases:
        v = await safe_judge(create, c["rubric"], c["transcript"])
        judge_usage = judge_usage + v.usage
        if v.verdict == c["expected"]:
            agree += 1
        else:
            print(f"calibration {c['id']}: expected {c['expected']}, judge said {v.verdict} ({v.reason})", file=sys.stderr)
    calibration = (agree, len(calibration_cases))

    pass_rate = sum(r.passed for r in results) / len(results)
    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else None
    print(format_report(lang="python", version=PROMPT_VERSION, agent_model=AGENT_MODEL, judge_model=JUDGE_MODEL,
                        cases=results, agent_usage=agent_usage, judge_usage=judge_usage,
                        calibration=calibration, baseline=baseline))

    if "--save-baseline" in sys.argv:
        calibrated, reasons = gate(pass_rate, calibration, None)  # never save a baseline graded by an uncalibrated judge
        if not calibrated:
            print(f"baseline not saved: {'; '.join(reasons)}", file=sys.stderr)
            return 1
        BASELINE.write_text(json.dumps({"passRate": pass_rate, "version": PROMPT_VERSION}, indent=2) + "\n")
        print(f"baseline saved: {pass_rate * 100:.1f}% for {PROMPT_VERSION}")
        return 0
    ok, _ = gate(pass_rate, calibration, baseline)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
