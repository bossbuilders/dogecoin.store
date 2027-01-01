// The JavaScript checker of the ÐSocial rules gives the recorded answer for every vector.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { answer } from '../../dsocial/rules/cli.mjs';
import { canon } from '../../dsocial/rules/rules.mjs';

const lines = readFileSync(new URL('../../dsocial/spec/vectors.jsonl', import.meta.url), 'utf8').trim().split('\n').map((l) => JSON.parse(l));
test('every ÐSocial vector', async (t) => {
  assert.ok(lines.length > 100);
  for (const v of lines) await t.test(v.name, async () => assert.equal(canon(await answer(v.q)), canon(v.want)));
});
