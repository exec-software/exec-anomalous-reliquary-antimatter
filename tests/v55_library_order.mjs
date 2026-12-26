import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner, legacy, invalid] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
let chooser;
const awaiting = new Map();
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  if (message.method === 'Page.fileChooserOpened') chooser = message.params.backendNodeId;
  awaiting.get(message.id)?.(message);
  awaiting.delete(message.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const settled = new Promise(resolve => awaiting.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await settled;
  assert(!message.error && !message.result?.exceptionDetails, `Browser command failed: ${method}`);
  return message.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, userGesture: true, awaitPromise: true })).result.value;
}

async function waitFor(expression) {
  for (let retry = 0; retry < 180; retry += 1) {
    if (await evaluate(`Promise.resolve(${expression}).then(Boolean)`)) return;
    await delay(50);
  }
  throw new Error(`Renderer did not reach ${expression}`);
}

const button = label => `[...document.querySelectorAll('button')].find(node =>
  node.getClientRects().length && node.textContent.trim() === ${JSON.stringify(label)})`;

async function click(label) {
  await waitFor(`(${button(label)}) && !(${button(label)}).disabled`);
  await evaluate(`(${button(label)}).click()`);
}

async function choose(file) {
  chooser = undefined;
  await click('Import v55 Library order');
  for (let retry = 0; !chooser && retry < 90; retry += 1) await delay(40);
  assert(chooser, 'The Library order chooser did not open');
  await command('DOM.setFileInputFiles', { files: [file], backendNodeId: chooser });
}

const rows = `[...document.querySelectorAll('[aria-label="Model Library"] [data-model-root][draggable="true"]')]
  .map(row => row.querySelector('button[aria-label^="Open "]')?.getAttribute('aria-label'))`;
const rowOrder = (...names) => `JSON.stringify(${rows}) === ${JSON.stringify(JSON.stringify(names.map(name => 'Open ' + name)))}`;

try {
  await command('Page.enable');
  await command('Page.setInterceptFileChooserDialog', { enabled: true });
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  await waitFor('window.electronAPI?.providers && document.querySelector("textarea")');
  await evaluate('window.dispatchEvent(new KeyboardEvent("keydown", { key: ",", ctrlKey: true }))');
  await click('Models');
  await waitFor(rowOrder('Alpha', 'Bravo', 'Charlie'));
  await choose(invalid);
  await waitFor('document.body.innerText.includes("Choose a version 1 library-order.json")');
  await waitFor(rowOrder('Alpha', 'Bravo', 'Charlie'));
  await choose(legacy);
  await waitFor('document.body.innerText.includes("Library order imported for 3 models.")');
  await waitFor(rowOrder('Alpha', 'Charlie', 'Bravo'));
  await choose(legacy);
  await waitFor('document.body.innerText.includes("No new Library order entries to import.")');
  assert(await evaluate(rowOrder('Alpha', 'Charlie', 'Bravo')));
  await evaluate(`(() => {
    const from = document.querySelector('[aria-label="Open Bravo"]').closest('[data-model-root]');
    from.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: new DataTransfer() }));
  })()`);
  await evaluate(`(() => {
    const to = document.querySelector('[aria-label="Open Charlie"]').closest('[data-model-root]');
    to.dispatchEvent(new DragEvent('drop', { bubbles: true, dataTransfer: new DataTransfer() }));
  })()`);
  await waitFor(rowOrder('Alpha', 'Bravo', 'Charlie'));
  await waitFor(`window.electronAPI.providers.orderGet().then(result =>
    result.order[1] === 'fixture:bravo' && result.order.includes('fixture:gone 🧪'))`);
  console.log('The packaged Models settings picker imported the legacy order, refreshed the visible tree, and preserved absent models after a drag.');
} finally {
  socket.close();
}
