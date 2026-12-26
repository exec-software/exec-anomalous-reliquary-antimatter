import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const pending = new Map();
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  pending.get(message.id)?.(message);
  pending.delete(message.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const settled = new Promise(resolve => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await settled;
  assert(!message.error && !message.result?.exceptionDetails, `Browser command failed: ${method} (${JSON.stringify(message.result?.exceptionDetails ?? message.error)})`);
  return message.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;
}

async function waitFor(expression) {
  for (let retry = 0; retry < 200; retry += 1) {
    if (await evaluate(expression)) return;
    await delay(70);
  }
  throw new Error(`Renderer did not reach ${expression}. Visible text: ${await evaluate('document.body.innerText.slice(-2400)')}`);
}

function button(label) {
  return `[...document.querySelectorAll('button')].find(node =>
    node.getClientRects().length && !node.matches(':disabled') && node.textContent.trim() === ${JSON.stringify(label)})`;
}

async function click(label) {
  await waitFor(`Boolean(${button(label)})`);
  await evaluate(`(${button(label)}).click()`);
}

async function checkbox(scope, label) {
  const input = `[...document.querySelectorAll(${JSON.stringify(`${scope} label`)})]
    .find(node => node.textContent.includes(${JSON.stringify(label)}))?.querySelector('input[type="checkbox"]')`;
  await waitFor(`Boolean(${input})`);
  await evaluate(`(${input}).click()`);
}

const text = (contents) => `document.body.innerText.includes(${JSON.stringify(contents)})`;

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  await click('Import an Antimatter profile');
  await click('Choose Antimatter profile folder');
  await waitFor(text('Previous Antimatter'));

  await click('Review sources');
  await checkbox('dialog[open]', 'https://example.invalid/v1');
  await click('Import selected');
  await waitFor(text('1 source imported.'));
  await click('Open Models settings');
  await waitFor(text('Enable connection'));
  await click('Profile migration');
  await waitFor(text('Previous Antimatter'));

  await click('Open chat import');
  await click('Review conversations');
  await checkbox('fieldset', 'Explicit v55 placement');
  await click('Read project groups');
  await waitFor(text('Keep v55 project groups'));
  await click('Import 1 selected');
  await waitFor(text('Imported 1 chat.'));

  await click('Review prompts');
  await checkbox('dialog[open]', 'Fixture prompt');
  await click('Import selected');
  await waitFor(text('Imported 1 prompt into Prompt Studio.'));
  await click('Find Agent profiles');
  await click('Review fixture-agent.yml');
  await click('Import agent');
  await waitFor(text('Saved Agent Fixture Agent.'));

  await click('Import Appearance');
  await click('Replace Appearance');
  await waitFor(text('Imported Appearance.'));
  await click('Import Desktop controls');
  await click('Replace Desktop controls');
  await waitFor(text('Imported Desktop controls.'));
  await click('Import About you');
  await click('Replace About you');
  await waitFor(text('Imported About you.'));
  await click('Import Assistant');
  await click('Replace Assistant');
  await waitFor(text('Imported Assistant.'));
  await click('Import Notifications');
  await click('Replace Notifications');
  await waitFor(text('Imported Notifications.'));
  await click('Choose another profile folder');
  await waitFor(`Boolean(${button('Choose Antimatter profile folder')})`);
} finally {
  socket.close();
}
