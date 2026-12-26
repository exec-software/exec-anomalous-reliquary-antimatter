// Run the real bridge, NILDATA parser and desktop authority checks. Delay only
// the loopback replies so refresh, cancellation and editor races are repeatable.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { setImmediate as tick } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const { outputFiles } = buildSync({
  stdin: {
    contents: "export { nibEngine } from './src/ui-bridge/nibEngine'; export { openWorkspace } from './src/ui-bridge/workspace';",
    resolveDir: fileURLToPath(new URL('..', import.meta.url)),
  },
  bundle: true, format: 'esm', write: false, external: ['../../renderer/src/environment/store'],
});
const { nibEngine: api, openWorkspace } = await import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));

const source = `nildata 1
object
  schema is "nib.workspace.v1"
  targets is an array
    item is an object
      id is "game"
      directory is "game"
      stages is an array
        item is an object
          id is "base"
          command is an array
            item is "build"
          end array
        end object
        item is an object
          id is "compile"
          command is an array
            item is "build"
          end array
          requires is an array
            item is "base"
          end array
        end object
      end array
      launches is an array
        item is an object
          id is "play"
          command is an array
            item is "play"
          end array
        end object
      end array
    end object
  end array
end object
`;

const command = { targetId: 'game', stageId: 'compile', includePrerequisites: true };
const launch = { targetId: 'game', launchId: 'play' };
const calls = [];
const history = [];
const desktop = 'synthetic desktop';
const root = '/fixture/project';
globalThis.window = { setTimeout, setInterval, clearInterval };
let identity = 'first';
let version = 0;
let manifest = source;
let scans = 0;
let holdScan;
let holdStart;
let nextPhase = 'done';
let active = null;
let selected = null;
const success = result => Response.json({ ok: true, result });

globalThis.fetch = async (url, options) => {
  assert.equal(url, '/api/bridge');
  const { channel, args } = JSON.parse(options.body);
  if (channel === 'env:open') return success({ root, identity, entries: [] });
  assert.deepEqual(args.slice(0, 3), [root, 'chat', identity]);
  const action = channel.replace(/^nib-engine:/, '');
  const input = args[3];
  const privileged = ['build', 'launch', 'version-gate', 'cancel'].includes(action);
  assert.deepEqual(args.slice(4), privileged ? [desktop] : []);
  calls.push({ action, input });
  if (action === 'workspace') {
    scans++;
    const snapshot = { root, source: manifest, openedAt: root, searched: root + '/nib.workspace.nildata',
      digest: 'revision-' + version, selectedTargetId: selected, levelsUp: 0, suggestedTargetId: 'game',
      states: [{ targetId: 'game', version: { version: String(version), gate: 'unknown' }, stages: [] }] };
    const blocked = holdScan;
    holdScan = undefined;
    await blocked?.promise;
    return success(snapshot);
  }
  if (action === 'select') {
    selected = input.targetId;
    return success(true);
  }
  if (action === 'state') return success({ active, recent: history.map(({ id }) => ({ id })), blocked: null });
  if (action === 'run') return success(history.find(job => job.id === input.runId));
  if (action === 'cancel') {
    assert.equal(input.runId, active.id);
    history.unshift({ ...active, phase: 'cancelled' });
    active = null;
    version++;
    return success(true);
  }
  assert(['build', 'launch', 'version-gate'].includes(action));
  assert.equal(input.root, root);
  const job = { id: 'job-' + calls.length, what: input.stageId ?? action, phase: nextPhase, output: ['complete'] };
  if (nextPhase === 'running') active = job;
  else history.unshift(job);
  const blocked = holdStart;
  holdStart = undefined;
  await blocked?.promise;
  if (action !== 'version-gate') version++;
  return success(job.id);
};

assert.equal((await api.workspace()).workspace, null);
await openWorkspace(root, 'chat');
const [first, target, second] = await Promise.all([api.workspace(), api.target('game'), api.workspace(true)]);
assert.equal(scans, 1);
assert.equal(first.workspace.targets[0].id, 'game');
assert.deepEqual(first, second);
assert.deepEqual(first.states[0], target);
await api.select('game');
await assert.rejects(api.build(command), /desktop window/);
assert(!calls.some(call => call.action === 'build'));
window.__antimatterWindowAuthority = desktop;
assert.equal((await api.versionGate('game')).gate, 'pass');
assert.equal((await api.target('game')).version.gate, 'pass');
assert.equal(scans, 1);

// A subscriber that reads artifacts as soon as the process exits must see
// each completed stage. Its refresh cannot change the approved chain digest.
const paints = [];
const off = api.onPipeline(({ active }) => { if (!active) paints.push(api.target('game')); });
assert.equal((await api.build(command)).length, 2);
off();
assert.deepEqual((await Promise.all(paints)).map(item => item.version.version), ['1', '2']);
assert.deepEqual(calls.filter(call => call.action === 'build').map(({ input }) => [input.stageId, input.digest]),
  [['base', 'revision-0'], ['compile', 'revision-0']]);
assert.equal((await api.workspace()).selectedTargetId, 'game');

// A late pre-launch scan must not re-enter the cache or return a blank view.
const slow = holdScan = Promise.withResolvers();
const job = holdStart = Promise.withResolvers();
const launching = api.launch(launch);
await tick();
const stale = api.workspace(true);
job.resolve();
await launching;
const fresh = await api.workspace();
slow.resolve();
assert.equal(fresh.states[0].version.version, '3');
assert.deepEqual(await stale, fresh);

// Failed jobs can write partial artifacts. An immediate next launch also
// refreshes the pinned manifest without requiring the panel to be reopened.
nextPhase = 'failed';
await api.launch(launch);
await api.launch(launch);
assert.equal(calls.filter(call => call.action === 'launch').at(-1).input.digest, 'revision-4');
assert.equal((await api.target('game')).version.version, '5');

// Cancellation before admission must never start the dependent stage.
nextPhase = 'running';
const pending = holdStart = Promise.withResolvers();
const starting = api.build(command);
await tick();
await assert.rejects(api.launch(launch), /already running/);
await api.cancel();
pending.resolve();
assert.equal((await starting).length, 1);
assert.equal(calls.filter(call => call.action === 'cancel').length, 1);
assert.equal((await api.target('game')).version.version, String(version));

// Inherited jobs have no local token after a desktop reload.
active = { id: 'external', what: 'compile', phase: 'running' };
await api.state();
history.unshift({ ...active, phase: 'done' });
active = null;
version++;
await api.state();
assert.equal((await api.target('game')).version.version, String(version));

// Reopening the same path with another identity invalidates old results.
const old = holdScan = Promise.withResolvers();
const waiting = api.workspace(true);
identity = 'second';
version++;
await openWorkspace(root, 'chat');
const replacement = await api.workspace();
old.resolve();
assert.match((await waiting).error, /workspace changed/);
assert.deepEqual(await api.workspace(), replacement);
assert.equal(replacement.states[0].version.version, String(version));

manifest = 'invalid';
assert((await api.workspace(true)).error);
await assert.rejects(api.launch(launch), /refresh a Nib workspace/);
console.log('Nib bridge coalescing, invalidation, prerequisites, cached gates, cancellation and editor identity passed.');
