import assert from 'node:assert/strict';
import { access, readFile, writeFile } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';

const [debug, url, owner, expectedArgs, expectedResult, checkpointFixture] = process.argv.slice(2);
const draftText = 'Draft from a competing saved checkpoint.';
const socket = new WebSocket(debug);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
const waiting = new Map();
let sequence = 0;
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  waiting.get(message.id)?.(message);
  waiting.delete(message.id);
});
async function command(method, params = {}) {
  const id = ++sequence;
  const read = new Promise(resolve => waiting.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await read;
  assert(!message.error && !message.result?.exceptionDetails, JSON.stringify(message));
  return message.result;
}
async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result.value;
}
async function wait(expression) {
  const until = Date.now() + 16000;
  while (Date.now() < until) {
    if (await evaluate(expression)) return;
    await delay(50);
  }
  throw new Error(`Historical tool UI timed out waiting for ${expression}`);
}

function observe(token, gateArchive) {
  Object.defineProperty(window, '__antimatterWindowAuthority', { value: token });
  window.toolTextExchanges = [];
  window.archiveCommits = [];
  window.releaseArchive = [];
  window.savedDraft = '';
  window.completedSaves = 0;
  window.autosaveReceipts = [];
  const fetchOriginal = window.fetch.bind(window);
  window.fetch = async (address, options) => {
    const call = (address === '/api/bridge' || address === '/api/chat-payload') && typeof options?.body === 'string'
      ? JSON.parse(options.body) : undefined;
    let archive;
    if (gateArchive && call?.channel === 'conversation:commit-historical-tool-archive') {
      archive = { scope: call.args.slice(2, 6) };
      window.archiveCommits.push(archive);
      await new Promise(resolve => window.releaseArchive.push(resolve));
    }
    const response = await fetchOriginal(address, options);
    if (archive) archive.status = response.status;
    if (call?.channel === 'conversations:save' && response.ok) {
      if (call.args[1] === 'receipt') {
        const { result } = await response.clone().json();
        window.autosaveReceipts.push({
          revision: result.revision,
          compact: !('drafts' in result) && result.threads.every((thread) => !('messages' in thread)),
          threadRevision: result.threads.find((thread) => thread.id === 'synthetic-tool-thread')?.revision,
        });
      }
      window.completedSaves++;
      window.savedDraft = call.args[0].drafts?.['synthetic-tool-thread']?.text ?? '';
    }
    if (call?.channel === 'conversation:historical-tool-text') {
      const payload = await response.clone().json();
      window.toolTextExchanges.push({ scope: call.args.slice(2), payload });
    }
    return response;
  };
}

async function mark(step, content = '') {
  await writeFile(`${checkpointFixture}.${step}`, content, { mode: 0o600 });
}

async function waitForMarker(step) {
  const until = Date.now() + 20000;
  while (Date.now() < until) {
    if (await access(`${checkpointFixture}.${step}`).then(() => true, () => false)) return;
    await delay(50);
  }
  throw new Error(`The checkpoint fixture did not reach ${step}`);
}

async function verifyCheckpoint() {
  await wait('window.releaseArchive?.length === 1');
  const scope = await evaluate('window.archiveCommits[0].scope');
  assert.equal(scope[3], 'workspace-read-activity');
  const receipts = await evaluate('window.autosaveReceipts');
  assert(receipts.length > 0 && receipts.every((receipt) => receipt.compact && receipt.revision > 0));
  assert(receipts.some((receipt) => receipt.threadRevision === scope[1]), JSON.stringify({ receipts, scope }));
  await mark('prepared', JSON.stringify(scope));
  await waitForMarker('import-options');
  const options = JSON.parse(await readFile(`${checkpointFixture}.import-options`, 'utf8'));
  const imported = await evaluate(`window.electronAPI.chatImports.commit(${JSON.stringify(options)})`);
  assert.equal(imported.importedThreadIds.length, 1);
  await mark('imported', imported.importedThreadIds[0]);
  await evaluate('window.releaseArchive.shift()()');
  await wait('window.archiveCommits[0].status === 422');
  await mark('stale');
  await waitForMarker('resume');

  await wait('window.releaseArchive?.length === 1');
  await wait('Boolean(document.querySelector(\'textarea[aria-label="Message"]:enabled\'))');
  await evaluate('document.querySelector(\'textarea[aria-label="Message"]\').focus()');
  await command('Input.insertText', { text: draftText });
  await wait(`window.savedDraft === ${JSON.stringify(draftText)}`);
  await evaluate('window.releaseArchive.shift()()');
  await wait('window.archiveCommits[1].status === 422');
  await mark('stale-checkpoint');
  await waitForMarker('resume-checkpoint');

  await wait('window.releaseArchive?.length === 1');
  await evaluate('window.releaseArchive.shift()()');
  await wait('window.archiveCommits[2].status === 200');
  assert.equal(await evaluate('window.autosaveReceipts.every((receipt) => receipt.compact)'), true);
  await verifyLazyRead();
  await mark('archived');
  await waitForMarker('delete');
  const actions = 'document.querySelector(\'[data-thread-row="synthetic-tool-thread"]\')?.parentElement.querySelector(\'button[aria-label^="Actions for"]\')';
  await wait(`Boolean(${actions})`);
  await evaluate(`(${actions}).click()`);
  const item = '[...document.querySelectorAll(\'[role="menuitem"]\')].find(action => action.textContent.trim() === "Delete")';
  await wait(`Boolean(${item})`);
  await evaluate(`(${item}).click()`);
  const confirm = '[...document.querySelectorAll(\'[role="alertdialog"] button\')].find(action => action.textContent.trim() === "Delete")';
  await wait(`Boolean(${confirm})`);
  await evaluate(`(${confirm}).click()`);
  await wait('!document.querySelector(\'[data-thread-row="synthetic-tool-thread"]\')');
  console.log('Normal desktop checkpoints promoted one read after refusing receipts made stale by an import and a later checkpoint.');
}

async function verifyLazyRead() {
  await wait('document.body.innerText.includes("The archived tool ran and finished.")');
  await wait('window.completedSaves > 0');
  assert.equal(await evaluate('window.toolTextExchanges.length'), 0);
  const disclosure = '[...document.querySelectorAll("button")].find(button => button.textContent.trim().startsWith("Worked"))';
  await wait(`Boolean(${disclosure})`);
  await evaluate(`(${disclosure}).click()`);
  const tool = '[...document.querySelectorAll("button[aria-label^=\\"Show details for\\"]")].find(button => button.getAttribute("aria-label").includes("héllo"))';
  await wait(`Boolean(${tool})`);
  assert.equal(await evaluate('window.toolTextExchanges.length'), 0);
  await evaluate(`(${tool}).click()`);
  await wait('window.toolTextExchanges.length === 1');
  const receipt = await evaluate('window.toolTextExchanges[0].scope');
  assert.deepEqual([receipt[0], ...receipt.slice(2)], ['synthetic-tool-thread', 'completed-message', 'workspace-read-activity']);
  assert(receipt[1] >= 1);
  const resolved = await evaluate(`(() => { const accepted = window.toolTextExchanges[0].payload;
    return accepted.ok && accepted.result.args === ${JSON.stringify(expectedArgs)}
      && accepted.result.result.startsWith(${JSON.stringify(expectedResult)}); })()`);
  assert.equal(resolved, true);
  console.log('The packaged desktop renderer requested exact historical text only when opening the tool card.');
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', { source: `(${observe})(${JSON.stringify(owner)}, ${Boolean(checkpointFixture)})` });
  await command('Page.navigate', { url: new URL('?surface=legacy', url).href });
  if (checkpointFixture) await verifyCheckpoint();
  else await verifyLazyRead();
} finally {
  socket.close();
}
