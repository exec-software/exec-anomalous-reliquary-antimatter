// Exercise the same settings action in a browser and a desktop WebView.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { setImmediate as tick } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const { outputFiles } = buildSync({
  entryPoints: [fileURLToPath(new URL('../renderer/src/surfacePreference.ts', import.meta.url))],
  bundle: true, format: 'esm', write: false,
});
const { onSurfaceChange, switchSurface } = await import(
  'data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64')
);

const owner = 'window-under-test';
const verb = 'co.antimatter.next.settings:select-interface';
const calls = [];
const changes = [];
globalThis.window = Object.assign(new EventTarget(), {
  location: new URL('http://127.0.0.1/?surface=lambda&other=preserve'),
  history: { replaceState: (_, __, url) => { window.location = url; } },
  setTimeout, clearTimeout,
});
globalThis.fetch = async (path, init) => {
  assert.equal(path, '/api/bridge');
  const { channel, args } = JSON.parse(init.body);
  if (channel === 'surface:open-layout') return Response.json({ ok: true, result: { version: 0, values: {} } });
  calls.push([channel, ...args]);
  if (channel === 'surface:set') return Response.json({ ok: true, result: args[0] });
  assert.equal(channel, verb);
  if (args[0] !== owner) return Response.json({ ok: false, error: 'Retired window' }, { status: 403 });
  return Response.json({ ok: true, result: args[1].surface });
};
const remove = onSurfaceChange(choice => changes.push(choice));

await switchSurface('legacy');
assert.deepEqual(calls.splice(0), [['surface:set', 'legacy']]);
assert.equal(window.location.search, '?other=preserve');

// A native view may still be waiting for the main window to bind its token.
window.webkit = { messageHandlers: { nilwebview: {} } };
const launch = switchSurface('lambda');
await tick();
assert.deepEqual(calls, []);
window.__antimatterWindowAuthority = owner;
window.dispatchEvent(new Event('antimatter:desktop-window-ready'));
await launch;
assert.deepEqual(calls.splice(0), [[verb, owner, { surface: 'lambda' }]]);

// A rejected action cannot remove the launch override or try the browser route.
window.location.searchParams.set('surface', 'lambda');
window.__antimatterWindowAuthority = 'retired';
await assert.rejects(switchSurface('legacy'), /Retired window/);
assert.deepEqual(calls.splice(0), [[verb, 'retired', { surface: 'legacy' }]]);
assert.equal(window.location.searchParams.get('surface'), 'lambda');
assert.deepEqual(changes, ['legacy', 'lambda']);
remove();
console.log('Browser and desktop interface actions, delayed window binding and refusal passed.');
