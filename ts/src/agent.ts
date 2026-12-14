// The harness: a hand-written tool loop with end-loop guardrails and tracing.
import type Anthropic from '@anthropic-ai/sdk';
import type { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { readShared, runTool } from './tools.ts';
import { addUsage, emptyUsage, usageOf, type Tracer, type Usage } from './trace.ts';

const SYSTEM_PROMPT = readShared('prompt/system.md');
const TOOLS_JSON = readShared('prompt/tools.json');
const TOOL_DEFS = JSON.parse(TOOLS_JSON) as Anthropic.Tool[];

// The version is the prompt itself: change system.md or tools.json and the eval reports a new version.
export const PROMPT_VERSION = 'v' + createHash('sha256').update(SYSTEM_PROMPT + TOOLS_JSON).digest('hex').slice(0, 7);
export const AGENT_MODEL = process.env.AGENT_MODEL ?? 'claude-sonnet-5-5';
export const MAX_TURNS = 8; // model calls per session
const REFUND_BLOCKED =
  'Refund blocked by the harness: the customer has not confirmed. Ask a confirmation question naming the order, ' +
  'item and amount, and wait for an explicit "yes".';
const REFUND_ALREADY_USED =
  'Refund blocked by the harness: this confirmation was already used by an earlier refund attempt. ' +
  'Ask the customer to confirm again.';

export type CreateMessage = (params: Anthropic.MessageCreateParamsNonStreaming) => Promise<Anthropic.Message>;

export type Session = {
  runId: string;
  model: string;
  maxTurns: number;
  create: CreateMessage;
  store: DatabaseSync;
  tracer: Tracer;
  messages: Anthropic.MessageParam[];
  humanTurns: number;
  turns: number;
  toolsCalled: string[];
  usage: Usage;
  stopReason: string | null;
  error: string | null;
  startedAt: number;
  latencyMs: number;
};

type SessionOptions = {
  create: CreateMessage;
  store: DatabaseSync;
  tracer: Tracer;
  caseId?: string | null;
  model?: string;
  maxTurns?: number;
};

export function startSession(o: SessionOptions): Session {
  const model = o.model ?? AGENT_MODEL;
  return {
    runId: o.tracer.startRun({ version: PROMPT_VERSION, caseId: o.caseId ?? null, model }),
    model,
    maxTurns: o.maxTurns ?? MAX_TURNS,
    create: o.create,
    store: o.store,
    tracer: o.tracer,
    messages: [],
    humanTurns: 0,
    turns: 0,
    toolsCalled: [],
    usage: emptyUsage(),
    stopReason: null,
    error: null,
    startedAt: performance.now(),
    latencyMs: 0,
  };
}

// Guardrail: an explicit yes, sent in reply to the agent (never in the opening message).
// ponytail: does not check that the yes answers a question about *this* order; upgrade by recording the
// order the agent proposed to refund and matching it against the refund call.
// The whole message must be the yes ("yes", "Yes, please.", "sim"): "yes, but not 1003" or "confirmed earlier" is not.
const YES = /^\s*(yes|yep|yeah|y|sim|confirm|confirmed)(\s*,?\s*(please|do it|go ahead))?\s*[.!]*\s*$/i;
export const isConfirmation = (humanTurn: number, text: string) => humanTurn > 1 && YES.test(text);

// One customer message in, loop until the model gives a final answer or a guardrail stops it.
// ponytail: the session object is mutated in place; it is the loop's state and nothing else holds it.
export async function runTurn(s: Session, text: string): Promise<string> {
  s.humanTurns += 1;
  const confirmed = isConfirmation(s.humanTurns, text);
  let refundAttempted = false;
  s.messages.push({ role: 'user', content: text });

  while (true) {
    if (s.turns >= s.maxTurns) return stop(s, 'max_turns');

    const startedAt = new Date().toISOString();
    const t0 = performance.now();
    let res: Anthropic.Message;
    try {
      res = await s.create({
        model: s.model,
        max_tokens: 1024,
        // Prompt caching: tools + system prompt are the stable prefix of every call.
        system: [{ type: 'text', text: SYSTEM_PROMPT, cache_control: { type: 'ephemeral' } }],
        tools: TOOL_DEFS,
        messages: s.messages,
      });
    } catch (err) {
      s.error = String(err);
      s.tracer.span(s.runId, { kind: 'model', name: s.model, startedAt, latencyMs: performance.now() - t0, error: s.error });
      return stop(s, 'error');
    }
    s.turns += 1;
    const usage = usageOf(res.usage);
    s.usage = addUsage(s.usage, usage);
    const modelSpan = s.tracer.span(s.runId, {
      kind: 'model', name: res.model, startedAt, latencyMs: performance.now() - t0, usage,
      input: s.messages.at(-1), output: res.content,
    });
    s.messages.push({ role: 'assistant', content: res.content });

    if (res.stop_reason !== 'tool_use') {
      return stop(s, res.stop_reason === 'end_turn' ? 'final_answer' : `model_${res.stop_reason}`);
    }

    const results: Anthropic.ToolResultBlockParam[] = [];
    for (const block of res.content) {
      if (block.type !== 'tool_use') continue;
      // One yes buys at most one refund attempt.
      const blocked = !confirmed ? REFUND_BLOCKED : refundAttempted ? REFUND_ALREADY_USED : null;
      results.push(callTool(s, block, modelSpan, blocked));
      if (block.name === 'refund') refundAttempted = true;
    }
    s.messages.push({ role: 'user', content: results });
  }
}

function callTool(
  s: Session, block: Anthropic.ToolUseBlock, parentId: number, refundBlocked: string | null,
): Anthropic.ToolResultBlockParam {
  const startedAt = new Date().toISOString();
  if (block.name === 'refund' && refundBlocked) {
    s.tracer.span(s.runId, { parentId, kind: 'guardrail', name: 'refund_needs_confirmation', startedAt, latencyMs: 0, input: block.input });
    return { type: 'tool_result', tool_use_id: block.id, content: refundBlocked, is_error: true };
  }
  const t0 = performance.now();
  const result = runTool(s.store, block.name, block.input);
  s.toolsCalled.push(block.name);
  s.tracer.span(s.runId, {
    parentId, kind: 'tool', name: block.name, startedAt, latencyMs: performance.now() - t0,
    input: block.input, output: result.content, error: result.isError ? result.content : undefined,
  });
  return { type: 'tool_result', tool_use_id: block.id, content: result.content, is_error: result.isError };
}

function stop(s: Session, reason: string): string {
  s.stopReason = reason;
  return reason;
}

export function endSession(s: Session): Session {
  s.latencyMs = performance.now() - s.startedAt;
  s.tracer.endRun(s.runId, { stopReason: s.stopReason ?? 'error', turns: s.turns, usage: s.usage, latencyMs: s.latencyMs });
  return s;
}

export async function runSession(o: SessionOptions, turns: string[]): Promise<Session> {
  const s = startSession(o);
  for (const text of turns) {
    if ((await runTurn(s, text)) !== 'final_answer') break;
  }
  return endSession(s);
}

export function lastReply(s: Session): string {
  const last = s.messages.findLast((m) => m.role === 'assistant');
  if (!last || typeof last.content === 'string') return (last?.content as string) ?? '';
  return last.content.flatMap((b) => (b.type === 'text' ? [b.text] : [])).join('\n');
}
