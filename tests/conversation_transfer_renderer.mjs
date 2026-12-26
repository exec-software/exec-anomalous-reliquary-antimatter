import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debug, origin, owner] = process.argv.slice(2);
const socket = new WebSocket(debug);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
const pending = new Map();
let sequence = 0;
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  pending.get(message.id)?.(message);
  pending.delete(message.id);
});
async function command(method, params) {
  const id = ++sequence;
  const reply = new Promise(resolve => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const value = await reply;
  assert(!value.error && !value.result?.exceptionDetails, JSON.stringify(value));
  return value.result;
}
async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result.value;
}

function watchTransfers(owner) {
  Object.defineProperty(window, '__antimatterWindowAuthority', { value: owner });
  window.__snapshotRequests = [];
  window.__scopedRequests = [];
  const fetchOriginal = window.fetch.bind(window);
  let heldLoad = false;
  let deliverLoad;
  const readyToUpdate = new Promise(resolve => { deliverLoad = resolve; });
  let sentUpdate = false;
  window.fetch = async (path, options) => {
    if (path === '/api/conversation-transfer') {
      window.__snapshotRequests.push(options.headers['X-Antimatter-Operation']);
    }
    const bridge = path === '/api/bridge' && typeof options?.body === 'string' ? JSON.parse(options.body) : null;
    if (bridge?.channel === 'conversations:load' && !heldLoad) {
      heldLoad = true;
      const baseline = await fetchOriginal(path, options);
      const { result } = await baseline.clone().json();
      window.__releaseSnapshot = null;
      return new Promise(resolve => {
        window.__releaseSnapshot = () => resolve(baseline);
        deliverLoad(result);
      });
    }
    if (bridge?.channel === 'remote:conversation-changes') {
      const cursor = { epoch: 'scoped-renderer-fixture', sequence: 1 };
      const packet = { cursor, reset: false, changes: [] };
      if (!sentUpdate) {
        sentUpdate = true;
        const saved = await readyToUpdate;
        const thread = saved.threads.find((item) => item.id === 'synthetic');
        thread.messages.push({ id: 'paired-change', role: 'assistant', content: 'Scoped update before full restore.' });
        const response = await fetchOriginal(path, { ...options, body: JSON.stringify({
          channel: 'conversations:save', args: [saved],
        }) });
        if (!response.ok) throw new Error('The fixture could not settle its scoped change.');
        packet.changes = [{ threadId: 'synthetic', kind: 'turn' }];
      }
      window.__sawScopedUpdate ||= bridge.args[2] === cursor.sequence;
      return Response.json({ ok: true, result: packet });
    }
    if (bridge?.channel === 'conversation-transfer:read-selection') {
      const response = await fetchOriginal(path, options);
      const { result } = await response.clone().json();
      window.__scopedRequests.push({ requested: bridge.args[2], returned: result?.stored?.threads.map((thread) => thread.id) });
      return response;
    }
    return fetchOriginal(path, options);
  };
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', { source: `(${watchTransfers})(${JSON.stringify(owner)})` });
  await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
  for (let check = 0; check <= 100; check++) {
    if (await evaluate('Boolean(window.__antimatterWindowAuthority && window.electronAPI?.conversations)')) break;
    if (check === 100) throw new Error('Packaged conversation bridge and desktop authority did not load.');
    await delay(100);
  }
  for (let check = 0; check <= 150; check++) {
    if (await evaluate('Boolean(window.__sawScopedUpdate && window.__releaseSnapshot)')) break;
    if (check === 150) throw new Error('The scoped refresh did not arrive ahead of the older full snapshot.');
    await delay(100);
  }
  assert.deepEqual(await evaluate('window.__scopedRequests'), [{ requested: ['synthetic'], returned: ['synthetic'] }]);
  await evaluate('window.__releaseSnapshot()');
  for (let check = 0; check <= 80; check++) {
    if (await evaluate('document.body.innerText.includes("Scoped update before full restore.") && document.body.innerText.includes("Unrelated scoped fixture")')) break;
    if (check === 80) throw new Error('Restoring the full snapshot lost the scoped change or the unrelated conversation.');
    await delay(100);
  }
  const result = await evaluate(`(async () => {
    const api = window.electronAPI.conversations;
    const initial = await api.load();
    const plain = 'a'.repeat(13 * 1024 * 1024);
    const payload = plain + '🪐';
    const large = { id: 'renderer-archive', createdAt: 2, title: 'Synthetic archive', projectId: '', messages: [
      { id: 'first', role: 'user', content: payload }, { id: 'second', role: 'assistant', content: plain },
    ] };
    const saved = await api.save({ ...initial, threads: [...initial.threads, large] });
    const beforeReceipt = window.__snapshotRequests.length;
    const receipt = await api.checkpoint({ ...saved, drafts: { ...saved.drafts, synthetic: { text: 'Saved draft', attachments: [] } } });
    const staged = window.__snapshotRequests.slice(beforeReceipt);
    const loaded = await api.load();
    const current = loaded.threads.find(thread => thread.id === large.id);
    const accepted = receipt.threads.find(thread => thread.id === large.id);
    return { matches: current?.messages[0].content === payload && current?.messages[1].content === plain,
      revision: loaded.revision === receipt.revision && receipt.revision > saved.revision && saved.revision > initial.revision,
      compact: accepted?.revision === current?.revision && Object.keys(receipt).sort().join() === 'revision,threads'
        && receipt.threads.every(thread => !('messages' in thread) && !('title' in thread))
        && staged.length > 50 && staged.every(operation => operation === 'write')
        && loaded.drafts.synthetic?.text === 'Saved draft',
      writes: window.__snapshotRequests.filter(operation => operation === 'write').length,
      reads: window.__snapshotRequests.filter(operation => operation === 'read').length };
  })()`);
  assert(result.matches && result.revision && result.compact && result.writes > 100 && result.reads > 100, JSON.stringify(result));
  process.stdout.write('Packaged renderer reconciled a scoped update before hydration and preserved the 26 MiB staged write and read.\n');
} finally {
  socket.close();
}
