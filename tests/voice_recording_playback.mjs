import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createRequire } from 'node:module';
import { setTimeout as delay } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const { outputFiles } = buildSync({
  stdin: {
    contents: "export * from './renderer/src/voice/recordingPlayback'; export * from './renderer/src/voice/speechOnset';",
    resolveDir: new URL('..', import.meta.url).pathname,
  },
  bundle: true, format: 'esm', write: false,
});
const { SpeechOnset, coordinateRecordingPlayback, openRecordingChannel } =
  await import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));

globalThis.window = globalThis;
const onset = new SpeechOnset();
const rate = 16000;
const frame = (ms, gain) => new Float32Array(rate * ms / 1000).fill(gain);
assert.equal(onset.push(frame(400, .034), rate), false);
assert.equal(onset.push(frame(100, .10), rate), false);
assert.equal(onset.push(frame(20, .01), rate), false);
assert.equal(onset.push(frame(279, .04), rate), false);
assert.equal(onset.push(frame(1, .07), rate), true);
const kept = [];
onset.drain((input, sourceRate) => {
  assert.equal(sourceRate, rate);
  kept.push(...input);
});
assert.equal(kept.length, 6400);
assert(Math.abs(kept[0] - .10) < .0001);
assert(Math.abs(kept.at(-1) - .07) < .0001);
assert.equal(onset.push(frame(1, .07), rate), false);
assert.equal(onset.push(frame(500, .50), 1), false);
assert.equal(onset.push(frame(501, .50), rate), false);

const key = randomUUID().replaceAll('-', '') + 'f'.repeat(16);
const parent = openRecordingChannel(key);
const child = openRecordingChannel(key);
const witness = openRecordingChannel('0'.repeat(48));
const observed = [];
let unrelated = false;
witness.onmessage = () => { unrelated = true; };
child.onmessage = ({ data }) => observed.push(data);
const waitFor = async (condition) => {
  const deadline = performance.now() + 1300;
  while (!condition()) {
    assert(performance.now() < deadline);
    await delay(10);
  }
};

let available = false;
const channel = coordinateRecordingPlayback(parent, () => { available = true; });
try {
  await waitFor(() => observed.filter(({ kind }) => kind === 'listen').length === 2);
  child.postMessage({ kind: 'ready' });
  await waitFor(() => available);
  const abort = new AbortController();
  let stopped = false;
  let permitted = false;
  const pending = channel.prepare(abort, () => { stopped = true; abort.abort(); return true; });
  void pending.then(() => { permitted = true; });
  await waitFor(() => observed.some(({ kind }) => kind === 'prepare'));
  const { id } = observed.find(({ kind }) => kind === 'prepare');
  child.postMessage({ kind: 'prepared', id: '0'.repeat(32) });
  await delay(35);
  assert.equal(permitted, false);
  child.postMessage({ kind: 'prepared', id });
  const permit = await pending;
  assert(permit);
  permit.start();
  await waitFor(() => observed.some(({ kind }) => kind === 'playing'));
  child.postMessage({ kind: 'interrupt', id: '0'.repeat(32) });
  await delay(35);
  assert.equal(stopped, false);
  child.postMessage({ kind: 'interrupt', id });
  await waitFor(() => observed.some(({ kind }) => kind === 'stopped'));
  assert.equal(stopped, true);
  assert.equal(abort.signal.aborted, true);

  const preparing = new AbortController();
  const next = channel.prepare(preparing, () => assert.fail('The next reply never started'));
  await waitFor(() => observed.filter(({ kind }) => kind === 'prepare').length === 2);
  const nextId = observed.findLast(({ kind }) => kind === 'prepare').id;
  child.postMessage({ kind: 'prepared', id: nextId });
  assert(await next);
  child.postMessage({ kind: 'closed' });
  await waitFor(() => preparing.signal.aborted);
  assert(observed.every((row) => row.kind !== 'playing' || row.id !== nextId));

  assert.equal(unrelated, false);
  assert(observed.every((row) => Object.keys(row).every((key) => key === 'kind' || key === 'id')));
} finally {
  channel.close();
  child.close();
  witness.close();
}
console.log('Voice onset, pre-roll bounds, exact playback acknowledgement and control-only channel passed.');
