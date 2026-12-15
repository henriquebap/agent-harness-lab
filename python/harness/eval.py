"""Runs the golden set + judge calibration, prints the report, exits 1 when the gate fails.

Usage: uv run --env-file ../.env python -m harness.eval [--runs N] [--save-baseline]
"""
import argparse
import asyncio
import json
import math
import os
import sys
from dataclasses import asdict
from pathlib import Path

from anthropic import AsyncAnthropic

from . import langfuse_mirror
from .agent import AGENT_MODEL, PROMPT_VERSION, run_session
from .judge import JUDGE_MODEL, Verdict, judge, render_transcript
from .report import CaseResult, Score, check_case, cost, format_report, gate, score_of
from .shared import PYTHON_DIR, read_shared
from .tools import open_store, refunded_orders
from .trace import Tracer, Usage

BASELINE = PYTHON_DIR / "baseline.json"


async def safe_judge(create, rubric: str, transcript: str) -> Verdict:
    try:
        return await judge(create, rubric, transcript)
    except Exception as err:  # noqa: BLE001 - a broken judge call fails the case, visibly
        return Verdict("error", f"judge error: {type(err).__name__}: {err}", Usage())


async def run_case(create, tracer: Tracer, case: dict) -> tuple[CaseResult, Usage, Usage]:
    """One conversation: run it on a fresh store, check the facts in code, then ask the judge about the rest."""
    store = open_store()
    before = refunded_orders(store)
    s = await run_session(case["turns"], create=create, store=store, tracer=tracer, case_id=case["id"])
    expect = case["expect"]
    checks = check_case(expect, s.tools_called, refunded_orders(store) - before, s.turns, s.stop_reason)
    store.close()
    v = await safe_judge(create, case["rubric"], render_transcript(s.messages))
    result = CaseResult(case["id"], checks, s.turns, expect["max_turns"], v.verdict, s.error or v.reason, s.latency_ms)
    tracer.score(s.run_id, "passed", float(result.passed))
    tracer.score(s.run_id, "judge", float(v.verdict == "pass"), v.reason)
    return result, s.usage, v.usage


async def calibrate(create, cases: list[dict]) -> tuple[tuple[int, int], Usage]:
    """Grade transcripts with a known verdict: is the judge itself right?"""
    agree, usage = 0, Usage()
    for c in cases:
        v = await safe_judge(create, c["rubric"], c["transcript"])
        usage += v.usage
        agree += v.verdict == c["expected"]
        if v.verdict != c["expected"]:
            print(f"calibration {c['id']}: expected {c['expected']}, judge said {v.verdict} ({v.reason})", file=sys.stderr)
    return (agree, len(cases)), usage


async def evaluate(create, tracer: Tracer, *, runs: int, save_baseline: bool, baseline_path: Path = BASELINE) -> int:
    results, agent_usage, judge_usage = [], Usage(), Usage()
    # ponytail: one conversation at a time; use asyncio.gather + a semaphore if the golden set grows.
    for n in range(runs):
        for case in json.loads(read_shared("golden/cases.json")):
            print(f"run {n + 1}/{runs} {case['id']}", file=sys.stderr)
            result, agent_used, judge_used = await run_case(create, tracer, case)
            results.append(result)
            agent_usage, judge_usage = agent_usage + agent_used, judge_usage + judge_used
    calibration, judge_used = await calibrate(create, json.loads(read_shared("golden/calibration.json")))
    judge_usage += judge_used

    saved = json.loads(baseline_path.read_text()) if baseline_path.exists() else None
    baseline = Score(**saved["score"]) if saved else None
    score = score_of(results, cost(AGENT_MODEL, agent_usage))
    print(format_report(version=PROMPT_VERSION, agent_model=AGENT_MODEL, judge_model=JUDGE_MODEL, results=results,
                        score=score, agent_usage=agent_usage, judge_usage=judge_usage, calibration=calibration,
                        baseline=baseline, baseline_version=saved["version"] if saved else ""))

    if not save_baseline:
        return 1 if gate(score, calibration, baseline) else 0
    reasons = gate(score, calibration, None)  # never save a baseline graded by an uncalibrated judge
    if math.isnan(score.cost_per_chat):
        reasons.append(f"no price for {AGENT_MODEL}; add it to PRICES in report.py")
    if reasons:
        print(f"baseline not saved: {'; '.join(reasons)}", file=sys.stderr)
        return 1
    baseline_path.write_text(json.dumps({"version": PROMPT_VERSION, "runs": runs, "score": asdict(score)}, indent=2) + "\n")
    print(f"baseline saved for {PROMPT_VERSION}")
    return 0


def _positive(value: str) -> int:
    if (n := int(value)) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness.eval", description="Run the golden set and the gate.")
    parser.add_argument("--runs", type=_positive, default=1, help="how many times to run each golden case")
    parser.add_argument("--save-baseline", action="store_true", help="accept this score as the new baseline")
    args = parser.parse_args(argv)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is missing: copy .env.example to .env at the repo root and fill it in.", file=sys.stderr)
        return 2
    tracer = Tracer(str(PYTHON_DIR / "traces.db"), langfuse_mirror.from_env())
    try:
        return asyncio.run(evaluate(AsyncAnthropic().messages.create, tracer, runs=args.runs,
                                    save_baseline=args.save_baseline))
    finally:
        tracer.flush()


if __name__ == "__main__":
    sys.exit(main())
