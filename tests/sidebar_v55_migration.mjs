import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, conversationFile, sidebarFile, cursor, gravity, gemini, opencode] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const commands = new Map();
const choosers = [];
socket.addEventListener('message', ({ data }) => {
  const packet = JSON.parse(data);
  if (packet.id) {
    commands.get(packet.id)?.(packet);
    commands.delete(packet.id);
  } else if (packet.method === 'Page.fileChooserOpened') {
    choosers.push(packet.params.backendNodeId);
  }
});

async function command(method, params = {}) {
  const id = ++sequence;
  const response = new Promise(resolve => commands.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const packet = await response;
  assert(!packet.error && !packet.result?.exceptionDetails, JSON.stringify(packet));
  return packet.result;
}

async function evaluate(expression, userGesture = false) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, userGesture })).result.value;
}

async function waitFor(expression) {
  const deadline = Date.now() + 9000;
  while (Date.now() < deadline) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await delay(50);
  }
  throw new Error(`Timed out waiting for ${expression}\n${await evaluate('document.body.innerText')}`);
}

const control = (label, selector = 'button') =>
  `[...document.querySelectorAll(${JSON.stringify(selector)})].find(node =>
    node.getClientRects().length && (node.getAttribute('aria-label') === ${JSON.stringify(label)} ||
      node.textContent.trim() === ${JSON.stringify(label)}))`;
const row = (name) => `[...document.querySelectorAll('[data-project-row]')].find(node =>
  node.querySelector('.truncate')?.textContent === ${JSON.stringify(name)})`;
const chatTitles = `[...document.querySelectorAll('[data-thread-row]')].map(node => node.querySelector('span.truncate')?.textContent)`;
const mainText = (text) => `document.body.innerText.includes(${JSON.stringify(text)})`;

async function click(expression) {
  await waitFor(`(${expression}) && !(${expression}).disabled`);
  await evaluate(`(${expression}).click(); true`, true);
}

async function choose(label, file) {
  await click(control(label));
  const deadline = Date.now() + 4000;
  while (!choosers.length && Date.now() < deadline) await delay(25);
  const backendNodeId = choosers.shift();
  assert(backendNodeId, `No file picker opened for ${label}`);
  await command('DOM.setFileInputFiles', { files: [file], backendNodeId });
}

try {
  await command('Page.enable');
  await command('Page.setInterceptFileChooserDialog', { enabled: true });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  if (cursor) {
    for (const [source, format, file] of [
      ['Cursor', 'Cursor export', cursor],
      ['Antigravity', 'Antigravity transcript', gravity],
      ['Gemini CLI', 'Gemini CLI session', gemini],
      ['OpenCode', 'OpenCode export', opencode],
    ]) {
      await click(control(`Import ${source} chats`));
      await waitFor(control('Choose files'));
      assert(!(await evaluate(`Boolean(${control('Preview local chats')})`)), 'No native scans in a browser');
      await choose('Choose files', file);
      await waitFor(mainText('Review 1 conversation'));
      assert(await evaluate(mainText(format)));
      assert(await evaluate(`(${control('Import 0 selected')}).disabled`));
      await click(control('Done'));
      await waitFor(`!(${control('Choose files')})`);
    }
  }
  await click(control('Import Claude chats'));
  await click(control('Import from Antimatter v55'));
  if (!sidebarFile) {
    await choose('Choose v55 profile folder', conversationFile);
    await waitFor(mainText('Review 1 conversation'));
    await click(control('Import Synthetic v55 tool history', 'input[type="checkbox"]'));
    await click(control('Import 1 selected'));
    await waitFor(mainText('Imported 1 chat.'));
  } else {
    await restoreGroups();
  }
} finally {
  socket.close();
}

async function restoreGroups() {
  await choose('Choose conversation file', conversationFile);
  await waitFor(mainText('Review 5 conversations'));
  await choose('Choose sidebar file', sidebarFile);
  await waitFor(`(${control('Import into project', 'select')})?.disabled`);
  await click(control('Import Explicit v55 placement', 'input[type="checkbox"]'));
  await click(control('Import Explicitly unlinked', 'input[type="checkbox"]'));
  await click(control('Import Redirected v55 chat', 'input[type="checkbox"]'));
  await click(control('Import Fallback v55 chat', 'input[type="checkbox"]'));
  await click(control('Import 4 selected'));
  await waitFor(mainText('Imported 4 chats.'));
  await click(control('Done'));

  await waitFor(control('Expand V55 parent'));
  assert(!(await evaluate(`Boolean(${row('V55 child')})`)));
  await click(control('Expand V55 parent'));
  await click(row('V55 child'));
  await waitFor(`${chatTitles}.includes('Redirected v55 chat')`);
  assert.deepEqual(await evaluate(chatTitles), [
    'Explicit v55 placement', 'Explicit v55 placement', 'Redirected v55 chat', 'Fallback v55 chat',
  ]);
  await click(control('Ungrouped'));
  await waitFor(`${chatTitles}.includes('Explicitly unlinked')`);
  assert.deepEqual(await evaluate(chatTitles), ['Explicitly unlinked']);
  console.log('Production renderer restored the project tree, collapse state, chat placement and saved order.');
}
