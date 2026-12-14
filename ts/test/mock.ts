// A scripted stand-in for client.messages.create: returns canned responses in order.
import type Anthropic from '@anthropic-ai/sdk';
import type { CreateMessage } from '../src/agent.ts';

type Scripted = { content: unknown[]; stop_reason: string };

export const text = (t: string): Scripted => ({ content: [{ type: 'text', text: t }], stop_reason: 'end_turn' });
export const toolUse = (...calls: [name: string, input: unknown][]): Scripted => ({
  content: calls.map(([name, input], i) => ({ type: 'tool_use', id: `tu_${name}_${i}`, name, input })),
  stop_reason: 'tool_use',
});

export function scripted(responses: Scripted[]): { create: CreateMessage; calls: Anthropic.MessageCreateParamsNonStreaming[] } {
  const calls: Anthropic.MessageCreateParamsNonStreaming[] = [];
  const create: CreateMessage = async (params) => {
    calls.push(structuredClone(params));
    const r = responses[calls.length - 1];
    if (!r) throw new Error('mock ran out of scripted responses');
    return {
      id: `msg_${calls.length}`, type: 'message', role: 'assistant', model: 'mock-model',
      content: r.content, stop_reason: r.stop_reason, stop_sequence: null,
      usage: { input_tokens: 10, output_tokens: 5, cache_read_input_tokens: 100, cache_creation_input_tokens: 0 },
    } as unknown as Anthropic.Message;
  };
  return { create, calls };
}
