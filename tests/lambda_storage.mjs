// Two renderer modules sharing one versioned host. Hold individual replies to
// cover the orderings a real desktop test cannot reproduce consistently.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { setImmediate as tick } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const { outputFiles } = buildSync({
  stdin: {
    contents: "export * from './lambda/ui/storage'; export { getToasts, dismissToast } from './renderer/src/toasts';",
    resolveDir: fileURLToPath(new URL('..', import.meta.url)),
  },
  bundle: true, format: 'esm', write: false,
});
const source = 'data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64');
const left = await import(source + '#first');
const right = await import(source + '#second');
const key = 'antimatter.lambda.views', theme = 'antimatter.lambda.theme', snap = 'antimatter.lambda.snap';
let saved = {version: 0, values: { [key]: 'Desk', [snap]: 'on' }};
let reads = 0;
let pauseCommit;
let fail = false;
globalThis.fetch = async (path, init) => {
  assert.equal(path, '/api/bridge');
  const {channel, args} = JSON.parse(init.body);
  if (channel === 'surface:open-layout') {
    reads++;
    return Response.json({ok: true, result: saved});
  }
  assert.equal(channel, 'surface:commit-layout');
  const [values, expected] = args;
  if (pauseCommit) await pauseCommit;
  if (fail) return Response.json({ok: false, error: 'Storage changed'}, {status: 422});
  if (saved.version !== expected) return Response.json({ok: true, result: null});
  saved = {version: expected + 1, values};
  return Response.json({ok: true, result: saved.version});
};

await Promise.all([left.restoreLayout(), left.restoreLayout(), right.restoreLayout()]);
assert.equal(reads, 2);
left.layoutStorage.setItem('foreign.app', 'no');
left.layoutStorage.setItem(theme, 'dark');
await left.flushLayout();
right.layoutStorage.removeItem(snap);
await right.flushLayout();
assert.deepEqual(saved.values, {[key]: 'Desk', [theme]: 'dark'});
assert.equal(right.layoutStorage.getItem(theme), 'dark');
let resume;
pauseCommit = new Promise(resolve => { resume = resolve; });
left.layoutStorage.setItem(key, 'Chat');
await tick();
left.layoutStorage.setItem(key, 'Focus');
left.layoutStorage.setItem(theme, 'light');
pauseCommit = undefined;
resume();
await left.flushLayout();
assert.deepEqual(saved.values, {[key]: 'Focus', [theme]: 'light'});
assert.equal(left.layoutStorage.getItem(snap), null);

// Never silently replace a different edit to the same arrangement library.
right.layoutStorage.setItem(key, 'Other');
await assert.rejects(right.flushLayout(), /another window/);
assert.equal(saved.values[key], 'Focus');
assert.equal(right.layoutStorage.getItem(key), 'Other');
assert.equal(right.getToasts().length, 1);
right.dismissToast(right.getToasts()[0].id);
fail = true;
left.layoutStorage.setItem(theme, 'dark');
await assert.rejects(left.flushLayout(), /Storage changed/);
left.dismissToast(left.getToasts()[0].id);
fail = false;
await left.flushLayout();
assert.equal(saved.values[theme], 'dark');
console.log('Two windows preserved independent changes, refused conflicting layouts and retried interrupted saves.');
