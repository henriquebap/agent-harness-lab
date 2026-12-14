// Runs the golden set + judge calibration, prints the report, exits 1 when the gate fails.
// Usage: npm run eval [-- --save-baseline]
import Anthropic from '@anthropic-ai/sdk';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { AGENT_MODEL, PROMPT_VERSION, runSession, type CreateMessage } from './agent.ts';
import { JUDGE_MODEL, judge, renderTranscript, type Verdict } from './judge.ts';
import { checkCase, formatReport, gate, type Baseline, type CaseResult, type Expect } from './report.ts';
import { countRefunds, openStore, readShared } from './tools.ts';
import { addUsage, emptyUsage, Tracer } from './trace.ts';

type GoldenCase = { id: string; turns: string[]; expect: Expect; rubric: string };
type CalibrationCase = { id: string; rubric: string; transcript: string; expected: 'pass' | 'fail' };

const here = (p: string) => fileURLToPath(new URL(p, import.meta.url));
const BASELINE = here('../baseline.json');

if (!process.env.ANTHROPIC_API_KEY) {
  console.error('ANTHROPIC_API_KEY is missing: copy .env.example to .env at the repo root and fill it in.');
  process.exit(2);
}

const client = new Anthropic();
const create: CreateMessage = (params) => client.messages.create(params);
const tracer = new Tracer(here('../traces.db'));
const cases = JSON.parse(readShared('golden/cases.json')) as GoldenCase[];
const calibrationCases = JSON.parse(readShared('golden/calibration.json')) as CalibrationCase[];

async function safeJudge(rubric: string, transcript: string): Promise<Verdict> {
  try {
    return await judge(create, rubric, transcript);
  } catch (err) {
    return { verdict: 'error', reason: `judge error: ${err}`, usage: emptyUsage() };
  }
}

// ponytail: cases run one at a time; parallelize with a small pool if the golden set grows.
let agentUsage = emptyUsage();
let judgeUsage = emptyUsage();
const results: CaseResult[] = [];
for (const c of cases) {
  process.stderr.write(`running ${c.id}\n`);
  const store = openStore();
  const before = countRefunds(store);
  const s = await runSession({ create, store, tracer, caseId: c.id }, c.turns);
  const checks = checkCase(c.expect, {
    toolsCalled: s.toolsCalled, refunds: countRefunds(store) - before, turns: s.turns, stopReason: s.stopReason,
  });
  const v = await safeJudge(c.rubric, renderTranscript(s.messages));
  agentUsage = addUsage(agentUsage, s.usage);
  judgeUsage = addUsage(judgeUsage, v.usage);
  results.push({
    id: c.id, checks, turns: s.turns, maxTurns: c.expect.max_turns, verdict: v.verdict,
    reason: s.error ?? v.reason, latencyMs: s.latencyMs,
    passed: checks.tools && checks.refunds && checks.turns && v.verdict === 'pass',
  });
}

let agree = 0;
for (const c of calibrationCases) {
  const v = await safeJudge(c.rubric, c.transcript);
  judgeUsage = addUsage(judgeUsage, v.usage);
  if (v.verdict === c.expected) agree += 1;
  else process.stderr.write(`calibration ${c.id}: expected ${c.expected}, judge said ${v.verdict} (${v.reason})\n`);
}
const calibration = { agree, total: calibrationCases.length };

const passRate = results.filter((r) => r.passed).length / results.length;
const baseline: Baseline | null = existsSync(BASELINE) ? JSON.parse(readFileSync(BASELINE, 'utf8')) : null;
console.log(formatReport({
  lang: 'ts', version: PROMPT_VERSION, agentModel: AGENT_MODEL, judgeModel: JUDGE_MODEL,
  cases: results, agentUsage, judgeUsage, calibration, baseline,
}));

if (process.argv.includes('--save-baseline')) {
  const calibrated = gate(passRate, calibration, null); // never save a baseline graded by an uncalibrated judge
  if (!calibrated.ok) {
    console.error(`baseline not saved: ${calibrated.reasons.join('; ')}`);
    process.exit(1);
  }
  writeFileSync(BASELINE, JSON.stringify({ passRate, version: PROMPT_VERSION }, null, 2) + '\n');
  console.log(`baseline saved: ${(passRate * 100).toFixed(1)}% for ${PROMPT_VERSION}`);
} else if (!gate(passRate, calibration, baseline).ok) {
  process.exit(1);
}
