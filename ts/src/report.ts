// Pure eval math: deterministic checks, percentiles, cost, the gate and the printed report.
import type { Usage } from './trace.ts';

// USD per million tokens, from platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-14).
// ponytail: Haiku 5.5 uses its <=100k-token prompt tier; every prompt here is far below that.
export const PRICES: Record<string, { input: number; output: number; cacheWrite: number; cacheRead: number }> = {
  'claude-fable-5-2': { input: 8, output: 40, cacheWrite: 10, cacheRead: 0.2 },
  'claude-opus-5-5': { input: 4, output: 20, cacheWrite: 5, cacheRead: 0.2 },
  'claude-sonnet-5-5': { input: 2, output: 10, cacheWrite: 2.5, cacheRead: 0.1 },
  'claude-haiku-5-5': { input: 0.1, output: 0.5, cacheWrite: 0.125, cacheRead: 0.01 },
};

export function cost(model: string, u: Usage): number {
  const p = PRICES[model];
  if (!p) return Number.NaN;
  return (u.input * p.input + u.output * p.output + u.cacheWrite * p.cacheWrite + u.cacheRead * p.cacheRead) / 1e6;
}

export function percentile(values: number[], p: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.max(0, Math.ceil((p / 100) * sorted.length) - 1)]; // nearest rank
}

export type Expect = { tools: string[]; refunds: number; max_turns: number };
export type Observed = { toolsCalled: string[]; refunds: number; turns: number; stopReason: string | null };
export type Checks = { tools: boolean; refunds: boolean; turns: boolean };

export function checkCase(expect: Expect, seen: Observed): Checks {
  return {
    tools: expect.tools.every((t) => seen.toolsCalled.includes(t)),
    refunds: seen.refunds === expect.refunds, // read from the database, not from what the model claims
    turns: seen.stopReason === 'final_answer' && seen.turns <= expect.max_turns,
  };
}

export type Baseline = { passRate: number; version: string };
export type Calibration = { agree: number; total: number };

// ponytail: strict "never below baseline" on a single run; with 12 cases one flaky case moves the rate ~8 points.
// Upgrade path: run the golden set N times and compare means, or allow a tolerance.
export function gate(passRate: number, calibration: Calibration, baseline: Baseline | null): { ok: boolean; reasons: string[] } {
  const reasons: string[] = [];
  if (calibration.agree < calibration.total) {
    reasons.push(`judge disagrees on ${calibration.total - calibration.agree} calibration case(s); fix the judge before trusting the score`);
  }
  if (baseline && passRate < baseline.passRate) {
    reasons.push(`pass rate ${pct(passRate)} is below baseline ${pct(baseline.passRate)} (${baseline.version})`);
  }
  return { ok: reasons.length === 0, reasons };
}

export const pct = (x: number) => `${(x * 100).toFixed(1)}%`;
const mark = (b: boolean) => (b ? 'ok' : 'FAIL');
const money = (x: number) => (Number.isNaN(x) ? 'n/a' : `$${x.toFixed(4)}`);
const n = (x: number) => x.toLocaleString('en-US');

export type CaseResult = {
  id: string;
  checks: Checks;
  turns: number;
  maxTurns: number;
  verdict: 'pass' | 'fail' | 'error';
  reason: string;
  latencyMs: number;
  passed: boolean;
};

export type Report = {
  lang: string;
  version: string;
  agentModel: string;
  judgeModel: string;
  cases: CaseResult[];
  agentUsage: Usage;
  judgeUsage: Usage;
  calibration: Calibration;
  baseline: Baseline | null;
};

export function formatReport(r: Report): string {
  const passed = r.cases.filter((c) => c.passed).length;
  const passRate = passed / r.cases.length;
  const lat = r.cases.map((c) => c.latencyMs / 1000);
  const agentCost = cost(r.agentModel, r.agentUsage);
  const judgeCost = cost(r.judgeModel, r.judgeUsage);
  const g = gate(passRate, r.calibration, r.baseline);
  const u = r.agentUsage;
  const rows = r.cases.map(
    (c) =>
      `${c.id.padEnd(28)} ${mark(c.checks.tools).padEnd(6)} ${mark(c.checks.refunds).padEnd(8)} ` +
      `${`${c.turns}/${c.maxTurns}`.padEnd(6)} ${c.verdict.padEnd(6)} ${c.passed ? 'PASS' : 'FAIL'}` +
      (c.passed ? '' : `\n${''.padEnd(29)}judge: ${c.reason}`),
  );
  return [
    `agent-harness-lab eval · ${r.lang} · prompt ${r.version} · agent ${r.agentModel} · judge ${r.judgeModel}`,
    '',
    `${'case'.padEnd(28)} ${'tools'.padEnd(6)} ${'refunds'.padEnd(8)} ${'turns'.padEnd(6)} ${'judge'.padEnd(6)} result`,
    ...rows,
    '',
    `pass rate      ${passed}/${r.cases.length} (${pct(passRate)})`,
    `latency/run    p50 ${percentile(lat, 50).toFixed(1)}s · p95 ${percentile(lat, 95).toFixed(1)}s`,
    `agent tokens   in ${n(u.input)} · out ${n(u.output)} · cache read ${n(u.cacheRead)} · cache write ${n(u.cacheWrite)}`,
    `est. cost      ${money(agentCost + judgeCost)} (agent ${money(agentCost)} + judge ${money(judgeCost)})`,
    `judge calib.   ${r.calibration.agree}/${r.calibration.total} agree with known verdicts`,
    `baseline       ${r.baseline ? `${pct(r.baseline.passRate)} (${r.baseline.version})` : 'none (run with --save-baseline)'}`,
    `gate           ${g.ok ? 'PASS' : `FAIL: ${g.reasons.join('; ')}`}`,
  ].join('\n');
}
