"""Pure eval math: deterministic checks, percentiles, cost, the gate and the printed report."""
import math
from dataclasses import dataclass

from .trace import Usage

# USD per million tokens, from platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-14).
# ponytail: Haiku 5.5 uses its <=100k-token prompt tier; every prompt here is far below that.
PRICES = {
    "claude-fable-5-2": {"input": 8, "output": 40, "cache_write": 10, "cache_read": 0.2},
    "claude-opus-5-5": {"input": 4, "output": 20, "cache_write": 5, "cache_read": 0.2},
    "claude-sonnet-5-5": {"input": 2, "output": 10, "cache_write": 2.5, "cache_read": 0.1},
    "claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_write": 0.125, "cache_read": 0.01},
}


def cost(model: str, u: Usage) -> float:
    p = PRICES.get(model)
    if p is None:
        return math.nan
    return (u.input * p["input"] + u.output * p["output"]
            + u.cache_write * p["cache_write"] + u.cache_read * p["cache_read"]) / 1e6


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]  # nearest rank


@dataclass(frozen=True)
class Checks:
    tools: bool
    refunds: bool
    turns: bool


def check_case(expect: dict, tools_called: list[str], refunds: int, turns: int, stop_reason: str | None) -> Checks:
    return Checks(
        tools=all(t in tools_called for t in expect["tools"]),
        refunds=refunds == expect["refunds"],  # read from the database, not from what the model claims
        turns=stop_reason == "final_answer" and turns <= expect["max_turns"],
    )


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


# ponytail: strict "never below baseline" on a single run; with 12 cases one flaky case moves the rate ~8 points.
# Upgrade path: run the golden set N times and compare means, or allow a tolerance.
def gate(pass_rate: float, calibration: tuple[int, int], baseline: dict | None) -> tuple[bool, list[str]]:
    agree, total = calibration
    reasons = []
    if agree < total:
        reasons.append(f"judge disagrees on {total - agree} calibration case(s); fix the judge before trusting the score")
    if baseline and pass_rate < baseline["passRate"]:
        reasons.append(f"pass rate {pct(pass_rate)} is below baseline {pct(baseline['passRate'])} ({baseline['version']})")
    return not reasons, reasons


@dataclass(frozen=True)
class CaseResult:
    id: str
    checks: Checks
    turns: int
    max_turns: int
    verdict: str
    reason: str
    latency_ms: float

    @property
    def passed(self) -> bool:
        c = self.checks
        return c.tools and c.refunds and c.turns and self.verdict == "pass"


def _mark(b: bool) -> str:
    return "ok" if b else "FAIL"


def _money(x: float) -> str:
    return "n/a" if math.isnan(x) else f"${x:.4f}"


def format_report(*, lang, version, agent_model, judge_model, cases, agent_usage, judge_usage,
                  calibration, baseline) -> str:
    passed = sum(c.passed for c in cases)
    pass_rate = passed / len(cases)
    lat = [c.latency_ms / 1000 for c in cases]
    agent_cost, judge_cost = cost(agent_model, agent_usage), cost(judge_model, judge_usage)
    ok, reasons = gate(pass_rate, calibration, baseline)
    u = agent_usage
    rows = []
    for c in cases:
        rows.append(f"{c.id:<28} {_mark(c.checks.tools):<6} {_mark(c.checks.refunds):<8} "
                    f"{f'{c.turns}/{c.max_turns}':<6} {c.verdict:<6} {'PASS' if c.passed else 'FAIL'}")
        if not c.passed:
            rows.append(f"{'':<29}judge: {c.reason}")
    base = f"{pct(baseline['passRate'])} ({baseline['version']})" if baseline else "none (run with --save-baseline)"
    return "\n".join([
        f"agent-harness-lab eval · {lang} · prompt {version} · agent {agent_model} · judge {judge_model}",
        "",
        f"{'case':<28} {'tools':<6} {'refunds':<8} {'turns':<6} {'judge':<6} result",
        *rows,
        "",
        f"pass rate      {passed}/{len(cases)} ({pct(pass_rate)})",
        f"latency/run    p50 {percentile(lat, 50):.1f}s · p95 {percentile(lat, 95):.1f}s",
        f"agent tokens   in {u.input:,} · out {u.output:,} · cache read {u.cache_read:,} · cache write {u.cache_write:,}",
        f"est. cost      {_money(agent_cost + judge_cost)} (agent {_money(agent_cost)} + judge {_money(judge_cost)})",
        f"judge calib.   {calibration[0]}/{calibration[1]} agree with known verdicts",
        f"baseline       {base}",
        f"gate           {'PASS' if ok else 'FAIL: ' + '; '.join(reasons)}",
    ])
