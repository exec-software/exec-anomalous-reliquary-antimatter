import assert from 'node:assert/strict';
import { coalesceCheckpointWrites } from '../renderer/src/lib/boundedCheckpoint.ts';

let live = { revision: 0, draft: 'First edit' };
const writes = [];
const gates = Array.from({ length: 4 }, () => Promise.withResolvers());

const checkpoint = coalesceCheckpointWrites(async () => {
  const index = writes.push({ ...live }) - 1;
  await gates[index].promise;
  live = { ...live, revision: live.revision + 1 };
  return live.revision;
});

const first = checkpoint();
live = { ...live, draft: 'Edit during save' };
const queued = checkpoint();
live = { ...live, draft: 'Final edit during save' };
assert.equal(checkpoint(), queued);
assert.deepEqual(writes, [{ revision: 0, draft: 'First edit' }]);

gates[0].resolve();
assert.equal(await first, 1);
assert.deepEqual(writes[1], { revision: 1, draft: 'Final edit during save' });
gates[1].resolve();
assert.equal(await queued, 2);

const failing = checkpoint();
live = { ...live, draft: 'Edit after rejected checkpoint' };
const recovery = checkpoint();
const rejected = assert.rejects(failing, /Synthetic write refusal/);
gates[2].reject(new Error('Synthetic write refusal'));
await rejected;
assert.deepEqual(writes[3], { revision: 2, draft: 'Edit after rejected checkpoint' });
gates[3].resolve();
assert.equal(await recovery, 3);

console.log('Conversation checkpoints preserve the latest edits and adopt revisions across slow or rejected writes.');
