import assert from 'node:assert/strict';
import { setTimeout } from 'node:timers/promises';

const socket = new WebSocket(process.argv[2]);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
const pending = new Map();
const catalogRequests = [];
let sequence = 0;
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  if (message.id !== undefined) {
    pending.get(message.id)?.(message);
    pending.delete(message.id);
  } else if (message.method === 'Network.requestWillBeSent' && message.params.request.url.endsWith('/api/bridge')) {
    const request = JSON.parse(message.params.request.postData ?? '{}');
    if (request.channel?.startsWith('hub:')) catalogRequests.push(request.channel);
  }
});

async function command(method, params = {}) {
  const id = ++sequence;
  const done = new Promise((resolve) => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const response = await done;
  assert(!response.error && !response.result?.exceptionDetails, JSON.stringify(response));
  return response.result;
}

async function evaluate(expression) {
  const response = await command('Runtime.evaluate', { expression, returnByValue: true });
  return response.result.value;
}

async function waitFor(expression) {
  for (let attempt = 0; attempt < 70; attempt++) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await setTimeout(100);
  }
  throw new Error(`Timed out: ${expression}\n${await evaluate('document.body.innerText')}`);
}

const button = (label) =>
  `[...document.querySelectorAll('button')].find(button => button.offsetWidth && button.textContent.trim() === ${JSON.stringify(label)})`;

async function click(expression) {
  await waitFor(expression);
  await evaluate(`${expression}.click(); true`);
}

async function verifyDownload(fromCache = false) {
  await click("document.querySelector('[data-repo=\"fixture/Browser\"]')");
  if (fromCache) await waitFor("document.querySelector('[data-variant]')?.textContent.includes('already on disk')");
  const download = button(fromCache ? 'Add' : 'Download');
  await waitFor(`${download} && !${download}.disabled`);
  await click(download);
  await waitFor("document.querySelector('[data-variant]')?.textContent.includes('downloaded')");
  const downloads = "[...document.querySelectorAll('button')].find(node => node.offsetWidth && /^Downloads(?: ·|$)/.test(node.textContent.trim()))";
  await click(downloads);
  await waitFor("[...document.querySelectorAll('section')].some(section => section.querySelector('h2')?.textContent === 'Downloaded' && [...section.querySelectorAll('[data-download]')].some(card => card.textContent.includes('Browser') && card.textContent.includes('Fixture-Q4_K_M.gguf')))");
  assert.equal(catalogRequests.filter(channel => channel === 'hub:download').length, 1);
  console.log(fromCache ? 'Discover displayed and added an importable local model.' :
    'Discover queued and displayed a verified download through the production renderer.');
}

async function verifyCatalog() {
  await waitFor("document.querySelector('[data-repo=\"fixture/Orion-GGUF\"]')");
  await click(button('Load more'));
  await waitFor("document.querySelector('[data-repo=\"fixture/Second-GGUF\"]')");
  await click("document.querySelector('[data-repo=\"fixture/Orion-GGUF\"]')");
  await waitFor("document.body.innerText.includes('license mit, apache-2.0')");
  await waitFor("document.body.innerText.toLowerCase().includes('vision projectors') && document.body.innerText.includes('Q4_K_M')");
  assert(await evaluate("document.body.innerText.includes('Gated: accept its terms on the model card')"));
  assert(await evaluate(`${button('Download')}?.disabled`));
  assert.equal(catalogRequests.filter(channel => channel === 'hub:search').length, 2);
  assert.equal(catalogRequests.filter(channel => channel === 'hub:model').length, 1);

  await click(button('Downloads'));
  await waitFor("document.body.innerText.includes('Nothing downloaded yet.')");
  assert(!catalogRequests.some(channel => ['hub:download', 'hub:setToken', 'hub:whoami'].includes(channel)), catalogRequests);
  console.log('Discover rendered public search, pagination and GGUF details. Gated download remained disabled.');
}

async function verifyRegistration(revision, variantKey) {
  const modelRow = (id) => `document.querySelector('[role="tree"] [title="${id}"]')`;
  await waitFor(modelRow('facts-q4_k_m'));
  assert(!(await evaluate(`Boolean(${modelRow('facts-q4_k_m-2')})`)));
  const input = JSON.stringify({ repoId: 'fixture/Facts', revision, variantKey });
  await command('Runtime.evaluate', {
    expression: `window.electronAPI.hub.download(${input})`,
    awaitPromise: true,
    returnByValue: true,
  });
  await waitFor(modelRow('facts-q4_k_m-2'));
  assert.equal(catalogRequests.filter(channel => channel === 'hub:download').length, 1);
  console.log('Models added the newly advertised Beholdd model while the Library stayed open.');
}

try {
  await command('Network.enable');
  await click(button('Settings'));
  await click(button('Models'));
  await waitFor(`${button('Library')}?.getAttribute('aria-pressed') === 'true'`);
  await setTimeout(600);
  assert(!catalogRequests.includes('hub:search') && !catalogRequests.includes('hub:model'), catalogRequests);

  const [mode, revision, variantKey] = process.argv.slice(3);
  if (mode === 'registration') await verifyRegistration(revision, variantKey);
  else {
    await click(button('Discover'));
    if (mode === 'download' || mode === 'cache') await verifyDownload(mode === 'cache');
    else await verifyCatalog();
  }
} finally {
  socket.close();
}
