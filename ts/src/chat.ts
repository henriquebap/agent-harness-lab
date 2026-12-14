// Talk to the agent yourself. Every message is traced to ts/traces.db. Empty line quits.
import Anthropic from '@anthropic-ai/sdk';
import { createInterface } from 'node:readline/promises';
import { fileURLToPath } from 'node:url';
import { AGENT_MODEL, PROMPT_VERSION, endSession, lastReply, runTurn, startSession } from './agent.ts';
import { openStore } from './tools.ts';
import { Tracer } from './trace.ts';

const client = new Anthropic();
const tracer = new Tracer(fileURLToPath(new URL('../traces.db', import.meta.url)));
const s = startSession({ create: (p) => client.messages.create(p), store: openStore(), tracer, maxTurns: 40 });
const rl = createInterface({ input: process.stdin, output: process.stdout });

console.log(`Kettle & Clay support · prompt ${PROMPT_VERSION} · ${AGENT_MODEL}. Try "where is order 1001?". Empty line quits.`);
while (true) {
  const text = (await rl.question('you> ')).trim();
  if (!text) break;
  const stop = await runTurn(s, text);
  console.log(`agent> ${lastReply(s)}`);
  if (stop !== 'final_answer') {
    console.log(`[harness stopped the session: ${stop}${s.error ? ` (${s.error})` : ''}]`);
    break;
  }
}
endSession(s);
rl.close();
console.log(`trace: run ${s.runId} in ts/traces.db (${s.turns} model calls)`);
