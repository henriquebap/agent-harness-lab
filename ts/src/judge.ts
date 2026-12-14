// LLM-as-judge with a small model, forced to answer through a tool so the verdict is always structured.
import type Anthropic from '@anthropic-ai/sdk';
import type { CreateMessage } from './agent.ts';
import { readShared } from './tools.ts';
import { usageOf, type Usage } from './trace.ts';

export const JUDGE_MODEL = process.env.JUDGE_MODEL ?? 'claude-haiku-5-5';
const JUDGE_PROMPT = readShared('prompt/judge.md');
const VERDICT_TOOL: Anthropic.Tool = {
  name: 'verdict',
  description: 'Record the grading decision.',
  input_schema: {
    type: 'object',
    properties: {
      reason: { type: 'string', description: 'One sentence explaining the decision.' },
      verdict: { type: 'string', enum: ['pass', 'fail'] },
    },
    required: ['reason', 'verdict'],
  },
};

// 'error' = the judge call itself failed: it never counts as a pass or as agreement with a known verdict.
export type Verdict = { verdict: 'pass' | 'fail' | 'error'; reason: string; usage: Usage };

export async function judge(create: CreateMessage, rubric: string, transcript: string): Promise<Verdict> {
  const res = await create({
    model: JUDGE_MODEL,
    max_tokens: 400,
    system: JUDGE_PROMPT,
    tools: [VERDICT_TOOL],
    tool_choice: { type: 'tool', name: 'verdict' },
    messages: [{ role: 'user', content: `<rubric>\n${rubric}\n</rubric>\n\n<transcript>\n${transcript}\n</transcript>` }],
  });
  const call = res.content.find((b) => b.type === 'tool_use');
  if (!call) throw new Error('judge returned no verdict');
  const { verdict, reason } = call.input as { verdict?: string; reason?: string };
  return { verdict: verdict === 'pass' ? 'pass' : 'fail', reason: reason ?? '', usage: usageOf(res.usage) };
}

const blockText = (content: Anthropic.ToolResultBlockParam['content']) =>
  typeof content === 'string' ? content : (content ?? []).map((b) => (b.type === 'text' ? b.text : `[${b.type}]`)).join('');

export function renderTranscript(messages: Anthropic.MessageParam[]): string {
  const lines: string[] = [];
  for (const m of messages) {
    const who = m.role === 'user' ? 'Customer' : 'Agent';
    if (typeof m.content === 'string') {
      lines.push(`${who}: ${m.content}`);
      continue;
    }
    for (const b of m.content) {
      if (b.type === 'text') lines.push(`${who}: ${b.text}`);
      else if (b.type === 'tool_use') lines.push(`[tool call] ${b.name} ${JSON.stringify(b.input)}`);
      else if (b.type === 'tool_result') lines.push(`[tool result] ${b.is_error ? '(error) ' : ''}${blockText(b.content)}`);
    }
  }
  return lines.join('\n');
}
