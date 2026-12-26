import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debug, origin, mode] = process.argv.slice(2);
const owner = process.env.FIXTURE_OWNER;
const socket = new WebSocket(debug);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const pending = new Map();
socket.addEventListener('message', ({ data }) => {
  const response = JSON.parse(data);
  pending.get(response.id)?.(response);
  pending.delete(response.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const waiting = new Promise((resolve) => pending.set(id, resolve));
  socket.send(JSON.stringify({ method, params, id }));
  const response = await waiting;
  assert(!response.error && !response.result?.exceptionDetails, JSON.stringify(response));
  return response.result;
}

const js = async (expression, awaitPromise = false) =>
  (await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise })).result.value;

async function wait(expression, timeout = 10000) {
  const deadline = Date.now() + timeout;
  do {
    const value = await js(expression);
    if (value) return value;
    await delay(35);
  } while (Date.now() < deadline);
  throw new Error(`Timed out waiting for ${expression}`);
}

const control = (scope, label, elements = 'button') => `[...((${scope})?.querySelectorAll('${elements}') ?? [])].find(b =>
  b.getClientRects().length && (b.getAttribute('aria-label') === ${JSON.stringify(label)} || b.textContent.trim() === ${JSON.stringify(label)}))`;
const section = name => `document.querySelector('section[aria-label="Engines on ${name}"]')`;
const fixture = 'window.__clusterFixture';
const main = 'document';
const dialog = 'document.querySelector(\'[role="alertdialog"]\')';
const text = (selector, content) => `(${selector})?.innerText.includes(${JSON.stringify(content)})`;

async function click(expression) {
  const location = await wait(`(() => {
    const target = ${expression};
    if (!target || target.disabled) return null;
    target.scrollIntoView({block:'nearest'});
    const box = target.getBoundingClientRect();
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 }; })()`);
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...location });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...location });
}

if (mode === 'registered-local') {
  try {
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {
      source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });`,
    });
    await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
    await click(control(main, 'Cluster'));
    const row = `[...(${section('This computer')})?.querySelectorAll('p') ?? []]
      .find(item => item.textContent === 'Synthetic llama-server')?.parentElement.parentElement`;
    await wait(text(row, 'Ready · externally managed'));
    assert.deepEqual(await js(`[...(${row}).querySelectorAll('button')].map(button =>
      [button.textContent.trim(), button.disabled])`), [['Restart', true], ['Stop', true]]);
    console.log('Registered local llama.cpp rendered as ready and externally managed, with disabled Restart and Stop.');
  } finally {
    socket.close();
  }
  process.exit(0);
}

const boot = (token) => {
  Object.defineProperty(window, '__antimatterWindowAuthority', { value: token });
  function engine(overrides = {}) {
    return { id: 'bundled-beholdd', name: 'Beholdd (native)', running: false, ready: false,
      ownership: null, busy: false, startable: true, ...overrides };
  }
  function node(name, key, detail = {}) {
    return { name, key, local: false, scopes: ['inventory', 'manage-engines'], report: null, vitals: null,
      engines: [engine()], errors: {}, updatedAt: Date.now(), ...detail };
  }
  const state = {
    snapshot: { nodes: [
      node('This computer', 'local', { local: true }),
      node('Managed node', '192.0.2.31:43129'),
      node('Busy node', '192.0.2.32:43129', { engines: [engine({ busy: true, running: true, ready: true, ownership: 'app' })] }),
      node('External node', '192.0.2.33:43129', { engines: [engine({ running: true, ready: true, ownership: 'external' })] }),
      node('Unhandled engine', '192.0.2.34:43129', { engines: [engine({ id: 'engine:other', name: 'Another engine' })] }),
      node('Inventory only', '192.0.2.35:43129', { scopes: ['inventory'] }),
      node('Offline node', '192.0.2.36:43129', { errors: { inventory: 'That box could not be reached.' } }),
      node('Waiting node', '192.0.2.37:43129', { engines: null }),
      node('Vulkan node', '192.0.2.38:43129', { scopes: ['inventory', 'manage-vulkan'],
        engines: [engine({ id: 'bundled-llama-vulkan', name: 'Vulkan router' })] }),
    ], actions: [], observedAt: Date.now(), vitalsAvailable: false, engineControlsAvailable: true, localEngineControlsAvailable: true },
    requests: [], offers: [], hold: false, oldSnapshot: null, nextError: null,
  };
  state.node = state.snapshot.nodes[1];
  state.local = state.snapshot.nodes[0];
  state.vulkan = state.snapshot.nodes.at(-1);
  window.__clusterFixture = state;
  const originalFetch = window.fetch;
  const reply = (result) => new Response(JSON.stringify({ ok: true, result }), { headers: {'Content-Type': 'application/json'} });
  window.fetch = async (url, options) => {
    if (url !== '/api/bridge' || options?.method !== 'POST') return originalFetch(url, options);
    const {channel, args} = JSON.parse(options.body);
    if (channel === 'cluster:snapshot') {
      if (args.length !== 1 || args[0] !== token) throw new Error('Missing fixture desktop authority for snapshot');
      const measured = structuredClone(state.snapshot);
      if (state.hold) {
        state.hold = false;
        await new Promise((resolve) => { state.oldSnapshot = resolve; });
      }
      return reply(measured);
    }
    if (channel === 'cluster:action') {
      state.requests.push(args);
      const node = [state.local, state.node, state.vulkan].find(item => item.key === args[1]);
      const canInterrupt = (node.local || (node !== state.vulkan && node.scopes.includes('interrupt-engines')))
        && node.engines[0].busy && args[2].action === 'restart';
      if (args[0] !== token || args[2].serverId !== node.engines[0].id || args[2].force !== canInterrupt)
        throw new Error('Action escaped scoped fixture!');
      if (state.nextError) {
        const error = state.nextError;
        state.nextError = null;
        return new Response(JSON.stringify({ ok: false, error }), { status:409, headers:{'Content-Type': 'application/json'} });
      }
      const running = args[2].action !== 'stop';
      node.engines = [engine({id: node.engines[0].id, name: node.engines[0].name, running, ready: running, ownership: running ? 'app' : null})];
      return reply(node.engines);
    }
    if (channel === 'node-agent:status') {
      return reply({ available: true, reportsAvailable: true, inventoryOnly: false, vitalsAvailable: true, engineControlsAvailable: true,
        enabled: true, running: true, address: null, port:43129, endpoint:null, certificatePin:null, interfaces:[], controllers:[] });
    }
    if (channel === 'node-agent:pairing-offer') {
      state.offers.push(args);
      return reply({id: 'synthetic-offer', endpoint: 'https://192.0.2.31:43129', scopes: args[1], expiresAt:Date.now()+120000});
    }
    return originalFetch(url, options);
  };
};

const managed = section('Managed node');
const start = control(managed, 'Start');
const stop = control(managed, 'Stop');
const restart = control(managed, 'Restart');
const dialogStop = control(dialog, 'Stop engine');
const dialogRestart = control(dialog, 'Restart engine');
const refresh = control(main, 'Refresh');

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `(${boot.toString()})(${JSON.stringify(owner)})`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
  await click(control(main, 'Cluster'));
  await wait(`(${start}) && !(${start}).disabled`);
  assert(await js(`(${control(section('Busy node'), 'Stop')}).disabled`));
  assert(await js(`(${control(section('Busy node'), 'Restart')}).disabled`));
  assert(await js(`(${control(section('External node'), 'Stop')}).disabled`));
  assert(await js(`(${control(section('External node'), 'Restart')}).disabled`));
  assert(await js(`(${control(section('Offline node'), 'Start')}).disabled`));
  assert(await js(`(${control(section('Unhandled engine'), 'Start')}).disabled`));
  assert(await js(text(section('Inventory only'), 'Engine control was not granted.')));
  assert(await js(text(section('Waiting node'), 'Reading engine inventory')));

  await js(`${fixture}.hold = true`);
  await click(refresh);
  await wait(`typeof ${fixture}.oldSnapshot === 'function'`);
  await click(start);
  await wait(`Boolean(${stop})`);
  assert.deepEqual(await js(`${fixture}.requests.map(([token,key,{requestId,...request}])=>[token,key,request])`),
    [[owner, '192.0.2.31:43129', { serverId: 'bundled-beholdd', action: 'start', force:false }]]);
  assert.match(await js(`${fixture}.requests[0][2].requestId`), /^[a-f0-9-]{36}$/);
  await js(`${fixture}.oldSnapshot()`);
  await wait(`(${refresh}) && !(${refresh}).disabled`);
  assert(await js(`Boolean(${stop})`), 'Earlier inventory must not overwrite the action result.');

  await click(stop);
  await click(control(dialog, 'Cancel'));
  assert.equal(await js(`${fixture}.requests.length`), 1);

  await click(restart);
  await js(`${fixture}.node.scopes = ['inventory']; document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(text(managed, 'Engine control was not granted.'));
  await click(dialogRestart);
  await wait(text("document.querySelector('[role=alert]')", 'no longer available'));
  assert.equal(await js(`${fixture}.requests.length`), 1);

  await js(`${fixture}.node.scopes = ['inventory','manage-engines']; document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(`Boolean(${stop})`);
  await js(`${fixture}.nextError = 'The other box refused to stop this engine.'`);
  await click(stop);
  await click(dialogStop);
  await wait(text("document.querySelector('[role=alert]')", 'other box refused'));
  await wait(`(${refresh}) && !(${refresh}).disabled`);
  assert(await js(text("document.querySelector('[role=alert]')", 'other box refused')));
  assert.equal(await js(`${fixture}.requests.length`), 2);

  await click(stop);
  await click(dialogStop);
  await wait(`Boolean(${start})`);
  assert.deepEqual(await js(`${fixture}.requests.slice(1).map(([token,key,{requestId,...request}])=>[token,key,request])`),
    Array.from({length:2}, () => [owner, '192.0.2.31:43129', { serverId: 'bundled-beholdd', action: 'stop', force:false }]));
  assert.equal(await js(`${fixture}.snapshot.nodes[0].engines[0].running`), false);

  await click(start);
  await click(restart);
  await click(control(dialog, 'Cancel'));
  assert.equal(await js(`${fixture}.requests.length`), 4);
  await click(restart);
  await click(dialogRestart);
  await wait(`${fixture}.requests.length === 5`);
  assert.deepEqual(await js(`${fixture}.requests.at(-1).slice(1).map((value,i) => i ? { serverId: value.serverId, action: value.action, force: value.force } : value)`),
    ['192.0.2.31:43129', { serverId: 'bundled-beholdd', action: 'restart', force: false }]);
  await wait(`(${restart}) && !(${restart}).disabled`);

  const local = section('This computer');
  const localRestart = control(local, 'Restart');
  await js(`Object.assign(${fixture}.local.engines[0], {running:true, ready:true, ownership:'app'}); document.dispatchEvent(new Event('visibilitychange'));`);
  await click(localRestart);
  await js(`${fixture}.local.engines[0].busy = true; document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(text(local, 'Serving active work'));
  await click(dialogRestart);
  await wait(text("document.querySelector('[role=alert]')", 'no longer available'));
  assert.equal(await js(`${fixture}.requests.length`), 5);
  await click(localRestart);
  await wait(text(dialog, 'This will interrupt active work on this engine.'));
  await click(control(dialog, 'Interrupt and restart'));
  await wait(`${fixture}.requests.length === 6`);
  assert.deepEqual(await js(`${fixture}.requests.at(-1).slice(0,2)`), [owner, 'local']);
  assert.equal(await js(`${fixture}.requests.at(-1)[2].force`), true);

  await js(`Object.assign(${fixture}.node.engines[0], {busy:true}); ${fixture}.node.scopes.push('interrupt-engines'); document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(text(managed, 'Serving active work'));
  await click(restart);
  await click(control(dialog, 'Interrupt and restart'));
  await wait(`${fixture}.requests.length === 7`);
  assert.deepEqual(await js(`${fixture}.requests.at(-1).slice(0,2)`), [owner, '192.0.2.31:43129']);
  assert.equal(await js(`${fixture}.requests.at(-1)[2].force`), true);

  const vulkan = section('Vulkan node');
  await click(control(vulkan, 'Start'));
  await wait(`${fixture}.requests.length === 8`);
  assert.deepEqual(await js(`${fixture}.requests.at(-1).slice(1).map((value,i) => i ? { serverId: value.serverId, action: value.action, force: value.force } : value)`),
    ['192.0.2.38:43129', { serverId: 'bundled-llama-vulkan', action: 'start', force: false }]);
  await js(`${fixture}.vulkan.engines[0].busy = true; ${fixture}.vulkan.scopes.push('manage-engines', 'interrupt-engines'); document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(text(vulkan, 'Serving active work'));
  assert(await js(`(${control(vulkan, 'Restart')}).disabled && (${control(vulkan, 'Stop')}).disabled`));
  await js(`${fixture}.vulkan.engines[0].busy = false; ${fixture}.vulkan.scopes = ['inventory', 'manage-engines']; document.dispatchEvent(new Event('visibilitychange'));`);
  await wait(`${text(vulkan, 'Ready')} && (${control(vulkan, 'Restart')}).disabled && (${control(vulkan, 'Stop')}).disabled`);
  assert.equal(await js(`${fixture}.requests.length`), 8);

  await click(control(main, 'Pair nodes'));
  const manageLabel = 'Allow starting, stopping, and restarting idle Beholdd engines managed by Antimatter';
  await wait(text('document.body', manageLabel));
  await click(control(main, 'Pairing code'));
  await wait(`${fixture}.offers.length === 1`);
  await click(control(main, 'Close'));
  await click(control(main, manageLabel, 'label'));
  await click(control(main, 'Pairing code'));
  await wait(`${fixture}.offers.length === 2`);
  assert.deepEqual(await js(`${fixture}.offers`), [[owner, ['inventory']], [owner, ['inventory','manage-engines']]]);
  await click(control(main, 'Close'));
  await click(control(main, 'Allow interrupting active work when stopping or restarting those engines', 'label'));
  await click(control(main, 'Pairing code'));
  await wait(`${fixture}.offers.length === 3`);
  assert.deepEqual(await js(`${fixture}.offers.at(-1)`), [owner, ['inventory','manage-engines','interrupt-engines']]);
  await click(control(main, 'Close'));
  await click(control(main, manageLabel, 'label'));
  await click(control(main, 'Allow starting, stopping, and restarting the idle Vulkan router managed by Antimatter', 'label'));
  await click(control(main, 'Pairing code'));
  await wait(`${fixture}.offers.length === 4`);
  assert.deepEqual(await js(`${fixture}.offers.at(-1)`), [owner, ['inventory','manage-vulkan']]);
  console.log('Cluster renderer gated Beholdd interruptions, refused out-of-scope or busy Vulkan, and issued an independent Vulkan grant.');
} finally {
  socket.close();
}
