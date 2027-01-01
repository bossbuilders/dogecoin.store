// Answers questions about the ÐSocial rules, one JSON object per line in, one line out. Used to compare the three checkers.
import { createInterface } from 'node:readline';
import * as core from '../../store/static/wallet/core.js';
import { rules, parse, canon, Refused } from './rules.mjs';

const R = rules(core);
export async function answer(q) {
  try {
    switch (q.op) {
      case 'canon': return { canon: canon(parse(q.text)) };
      case 'identity': return { id: await R.identity(q.origin) };
      case 'check': return await R.check(q.text, q.now);
      case 'control': return await R.control(q.address, q.entries, q.at);
      case 'history': return await R.history(q);
      default: throw new Error('unknown question');
    }
  } catch (e) { if (e instanceof Refused) return { refused: e.why }; throw e; }
}
if (process.argv[1] === import.meta.filename) {
  for await (const line of createInterface({ input: process.stdin })) console.log(canon(await answer(JSON.parse(line))));
}
