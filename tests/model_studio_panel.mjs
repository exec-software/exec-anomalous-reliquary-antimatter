// Drive the real panel bridge against the packaged Matrix service.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const [port, owner, id, phase] = process.argv.slice(2);
const origin = 'http://127.0.0.1:' + Number(port);
const nativeFetch = globalThis.fetch;
globalThis.window = { __antimatterWindowAuthority: owner };
globalThis.BroadcastChannel = undefined;
globalThis.fetch = (path, init) => {
  assert.equal(path, '/api/bridge');
  return nativeFetch(new URL(path, origin), { ...init, headers: { ...init.headers, Origin: origin } });
};

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const { outputFiles } = buildSync({
  entryPoints: [fileURLToPath(new URL('../src/ui-bridge/modelStudio.ts', import.meta.url))],
  bundle: true, format: 'esm', write: false, external: ['../../renderer/src/plugins/modelStudio/geometry'],
});
const { modelStudio } = await import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));
const update = patch => ({ op: 'update-mesh', meshId: 'triangle', patch });
const unlock = update({ locked: false });
const initial = (await modelStudio.read(id)).document;
assert.equal(initial.meshes[0].locked, phase === 'unlock');
const change = (...edits) => modelStudio.edit(id, initial.revision, edits);

if (phase === 'lock') {
  const locked = await change(update({ locked: true }));
  assert.equal(locked.document.meshes[0].locked, true);
  assert.equal(locked.document.revision, initial.revision + 1);
} else {
  assert.equal(phase, 'unlock');
  await assert.rejects(change(update({ visible: false })), /locked/);
  await assert.rejects(change({ op: 'remove-mesh', meshId: 'triangle' }), /locked/);
  await assert.rejects(change(update({ locked: false, name: 'Hidden edit' })), /locked/);
  await assert.rejects(change(unlock, update({ name: 'Hidden edit' })), /locked/);
  await assert.rejects(modelStudio.edit(id, initial.revision - 1, [unlock]), /changed/);
  assert.deepEqual((await modelStudio.read(id)).document, initial);
  const unlocked = await change(unlock);
  assert.deepEqual(unlocked.document.meshes[0], { ...initial.meshes[0], locked: false });
  const undone = await modelStudio.undo(id, unlocked.document.revision);
  assert.equal(undone.document.meshes[0].locked, true);
  const redone = await modelStudio.redo(id, undone.document.revision);
  assert.equal(redone.document.meshes[0].locked, false);
  const edited = await modelStudio.edit(id, redone.document.revision, [update({ name: 'Renamed' })]);
  assert.equal(edited.document.meshes[0].name, 'Renamed');
}
