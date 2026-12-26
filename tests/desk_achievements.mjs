import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const commands = new Map();
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  commands.get(message.id)?.(message);
  commands.delete(message.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const response = new Promise(resolve => commands.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await response;
  assert(!message.error && !message.result?.exceptionDetails,
    `${method}: ${JSON.stringify(message.error ?? message.result?.exceptionDetails)}`);
  return message.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, userGesture: true })).result.value;
}

async function waitFor(expression) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await delay(60);
  }
  throw new Error(`Renderer did not reach ${expression}`);
}

const button = (label) => `[...document.querySelectorAll('button')].find(node =>
  node.getClientRects().length && node.textContent.trim() === ${JSON.stringify(label)})`;

async function click(target) {
  await waitFor(`(${target}) && !(${target}).disabled`);
  await evaluate(`(${target}).click()`);
}

const text = (label) => `document.body.innerText.includes(${JSON.stringify(label)})`;
const desk = `document.querySelector('button[aria-label="Desk"]')`;
const send = `document.querySelector('button[aria-label="Send message"]')`;
const notice = (label) => text(`Unlocked — ${label}`);

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', { source: `
    Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });
  ` });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  await waitFor(`window.electronAPI?.achievements && ${send}`);
  await evaluate(`window.earned = []; window.electronAPI.achievements.onUnlocked(tile => window.earned.push(tile.id)); true`);

  await click(desk);
  await click(button('Achievements'));
  await waitFor(text('0 of 10 found'));
  assert.equal(await evaluate(`document.querySelectorAll('[aria-label="Locked"]').length`), 10);
  const headings = await evaluate(`[...document.querySelectorAll('h2')].map(node => node.textContent.trim())`);
  for (const label of ['Groundwork', 'Craft', 'Persistence', 'Curiosity']) assert(headings.includes(label), label);
  for (const secret of ['First Light', 'A Thousand Exchanges', 'messages.sent', '1000']) assert(!await evaluate(text(secret)));
  await click(button('Back'));

  await click(desk);
  await click(button('Whiteboard'));
  await waitFor(notice('On the Board'));
  await click(button('Settings'));
  await click(button('Models'));
  await waitFor(notice('Library Card'));
  await click(button('Appearance'));
  const palette = `document.querySelector('[aria-label="Appearance settings"] button[aria-pressed="false"]')`;
  await click(palette);
  await waitFor(notice('House Style'));
  await click(button('Models'));
  await click(button('Chats'));

  const permissions = `document.querySelector('button[title^="Permissions:"]')`;
  await click(permissions);
  await click(`document.querySelector('[aria-label="Permissions and working directory"] button')`);
  await waitFor(notice('Many Rooms'));
  await click(permissions);

  const composer = `document.querySelector('textarea[aria-label="Message"]')`;
  await waitFor(composer);
  await evaluate(`(() => {
    const input = ${composer};
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, 'Synthetic achievement prompt');
    input.dispatchEvent(new InputEvent('input', { bubbles: true }));
  })()`);
  await click(send);
  await waitFor(notice('First Light'));
  await waitFor(text('Fixture reply.'));

  await evaluate(`for (let i = 0; i < 24; i++) (${desk}).click(); true`);
  await waitFor(notice('Spin Cycle'));
  await click(desk);
  await click(button('Achievements'));
  await waitFor(text('6 of 10 found'));
  assert.equal(await evaluate(`document.querySelectorAll('[aria-label="Locked"]').length`), 4);
  assert(await evaluate(text('Pointed a conversation at a project folder ten times.')));
  assert(!await evaluate(text('A Thousand Exchanges')));
  assert.deepEqual(await evaluate('window.earned'), ['on-the-board', 'library-card', 'house-style', 'many-rooms', 'first-light', 'spin-cycle']);
  console.log('Desk, Whiteboard, Models, appearance, a real chat send, and workspace selection use the packaged renderer.');
} finally {
  socket.close();
}
