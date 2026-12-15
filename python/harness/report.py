"""Pure eval math: deterministic checks, percentiles, cost, the gate and the printed report."""
import math
from dataclasses import dataclass

from .trace import Usage

# USD per million tokens, from platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-14).
# ponytail: Haiku 5.5 uses its <=100k-token prompt tier; every prompt here is far below that.
PRICES = {
    "claude-sonnet-5-5": {"input": 2, "output": 10, "cache_write": 2.5, "cache_read": 0.1},
    "claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_write": 0.125, "cache_read": 0.01},
}

# How much worse than the baseline a new version may be before the gate fails.
PASS_RATE_TOLERANCE = 0.03  # 20 cases: one fluke in 3 runs (1/60) passes, a case that always fails (5%) does not
COST_TOLERANCE = 0.25
LATENCY_TOLERANCE = 0.50  # wide on purpose: API latency moves with the time of day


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


def check_case(expect: dict, tools_called: list[str], refunds: set[int], turns: int, stop_reason: str | None) -> Checks:
    return Checks(
        tools=all(t in tools_called for t in expect["tools"]),
        refunds=refunds == set(expect["refunds"]),  # which orders, read from the database, not from what the model says
        turns=stop_reason == "final_answer" and turns <= expect["max_turns"],
    )


@dataclass(frozen=True)
class CaseResult:
    """One golden case, run once."""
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


@dataclass(frozen=True)
class Score:
    """What the gate compares; also the content of baseline.json."""
    pass_rate: float
    cost_per_chat: float  # agent only, USD
    p50_s: float


def score_of(results: list[CaseResult], agent_cost: float) -> Score:
    return Score(
        pass_rate=sum(r.passed for r in results) / len(results),
        cost_per_chat=agent_cost / len(results),
        p50_s=percentile([r.latency_ms / 1000 for r in results], 50),
    )


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _money(x: float) -> str:
    return "n/a" if math.isnan(x) else f"${x:.4f}"


def gate(score: Score, calibration: tuple[int, int], baseline: Score | None) -> list[str]:
    """The reasons to reject this version. Empty list: the gate passes."""
    agree, total = calibration
    reasons = []
    if agree < total:
        reasons.append(f"judge disagrees on {total - agree} calibration case(s); fix the judge before trusting the score")
    if baseline is None:
        return reasons
    if score.pass_rate < baseline.pass_rate - PASS_RATE_TOLERANCE:
        reasons.append(f"pass rate {pct(score.pass_rate)} is below baseline {pct(baseline.pass_rate)}")
    if not score.cost_per_chat <= baseline.cost_per_chat * (1 + COST_TOLERANCE):  # written so that n/a (NaN) fails too
        reasons.append(f"cost per chat {_money(score.cost_per_chat)} is over baseline {_money(baseline.cost_per_chat)}")
    if score.p50_s > baseline.p50_s * (1 + LATENCY_TOLERANCE):
        reasons.append(f"p50 latency {score.p50_s:.1f}s is over baseline {baseline.p50_s:.1f}s")
    return reasons


def _mark(values) -> str:
    return "ok" if all(values) else "FAIL"


def _case_rows(results: list[CaseResult]) -> list[str]:
    by_case: dict[str, list[CaseResult]] = {}
    for r in results:
        by_case.setdefault(r.id, []).append(r)
    rows = []
    for case_id, runs in by_case.items():
        verdict = next((r.verdict for r in runs if r.verdict != "pass"), "pass")
        turns = f"{max(r.turns for r in runs)}/{runs[0].max_turns}"
        rows.append(f"{case_id:<28} {_mark(r.checks.tools for r in runs):<6} {_mark(r.checks.refunds for r in runs):<8} "
                    f"{turns:<6} {verdict:<6} {sum(r.passed for r in runs)}/{len(runs)}")
        rows += [f"{'':<29}judge: {r.reason}" for r in runs if not r.passed]
    return rows


def format_report(*, version: str, agent_model: str, judge_model: str, results: list[CaseResult], score: Score,
                  agent_usage: Usage, judge_usage: Usage, calibration: tuple[int, int],
                  baseline: Score | None, baseline_version: str = "") -> str:
    seconds = [r.latency_ms / 1000 for r in results]
    agent_cost, judge_cost = cost(agent_model, agent_usage), cost(judge_model, judge_usage)
    reasons = gate(score, calibration, baseline)
    u = agent_usage
    base = (f"{pct(baseline.pass_rate)} · {_money(baseline.cost_per_chat)}/chat · p50 {baseline.p50_s:.1f}s "
            f"({baseline_version})") if baseline else "none (run with --save-baseline)"
    return "\n".join([
        f"agent-harness-lab eval · prompt {version} · agent {agent_model} · judge {judge_model}",
        "",
        f"{'case':<28} {'tools':<6} {'refunds':<8} {'turns':<6} {'judge':<6} passed",
        *_case_rows(results),
        "",
        f"pass rate      {sum(r.passed for r in results)}/{len(results)} ({pct(score.pass_rate)})",
        f"latency/chat   p50 {score.p50_s:.1f}s · p95 {percentile(seconds, 95):.1f}s",
        f"agent tokens   in {u.input:,} · out {u.output:,} · cache read {u.cache_read:,} · cache write {u.cache_write:,}",
        f"est. cost      {_money(agent_cost + judge_cost)} (agent {_money(agent_cost)} + judge {_money(judge_cost)}) · "
        f"{_money(score.cost_per_chat)}/chat",
        f"judge calib.   {calibration[0]}/{calibration[1]} agree with known verdicts",
        f"baseline       {base}",
        f"gate           {'FAIL: ' + '; '.join(reasons) if reasons else 'PASS'}",
    ])
