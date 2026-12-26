import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, file, owner, appearance, invalidAppearance, profile, clearProfile, rejectedProfiles] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const commands = new Map();
let chooser;
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  if (message.method === 'Page.fileChooserOpened') chooser = message.params.backendNodeId;
  if (!message.id) return;
  commands.get(message.id)?.(message);
  commands.delete(message.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const response = new Promise(resolve => commands.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await response;
  assert(!message.error && !message.result?.exceptionDetails, `Browser command failed: ${method}`);
  return message.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, userGesture: true })).result.value;
}

async function waitFor(expression) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    if (await evaluate(`Boolean(${expression})`)) return;
    await delay(50);
  }
  throw new Error(`Renderer did not reach ${expression}`);
}

const button = (label) => `[...document.querySelectorAll('button')].find(node =>
  node.getClientRects().length && node.textContent.trim() === ${JSON.stringify(label)})`;

async function click(label) {
  const target = button(label);
  await waitFor(`(${target}) && !(${target}).disabled`);
  await evaluate(`(${target}).click()`);
}

async function choose(label, selected) {
  chooser = undefined;
  await click(label);
  const deadline = Date.now() + 3500;
  while (!chooser && Date.now() < deadline) await delay(40);
  assert(chooser, `The file chooser did not open for ${label}`);
  await command('DOM.setFileInputFiles', { files: [selected], backendNodeId: chooser });
}

try {
  await command('Page.enable');
  await command('Page.setInterceptFileChooserDialog', { enabled: true });
  await command('Page.addScriptToEvaluateOnNewDocument', { source: `
    Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });
    const request = window.fetch.bind(window);
    window.fetch = (url, options) => {
      if (url === '/api/bridge' && typeof options?.body === 'string') {
        const call = JSON.parse(options.body);
        if (call.channel === 'desktop:import-v55') window.fixtureImportKeys = Object.keys(call.args[0]).sort();
        if (call.channel === 'appearance:update') (window.fixtureAppearancePatches ??= []).push(call.args[0]);
        if (call.channel === 'user:set') (window.fixtureProfilePatches ??= []).push(call.args[0]);
      }
      return request(url, options);
    };
  ` });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  await waitFor('window.electronAPI?.desktop && document.querySelector("textarea")');
  await evaluate('window.dispatchEvent(new KeyboardEvent("keydown", { key: ",", ctrlKey: true }))');
  await click('Appearance');
  await choose('Import v55 desktop settings', file);
  await waitFor('document.body.innerText.includes("Desktop settings imported.")');
  assert.deepEqual(await evaluate('window.fixtureImportKeys'),
    ['alwaysOnTop', 'hotkeys', 'sendClickModifier', 'version', 'windowStyle']);
  await choose('Import v55 appearance', invalidAppearance);
  await waitFor('document.body.innerText.includes("The accent must be a six-digit hex color.")');
  assert.equal(await evaluate('window.fixtureAppearancePatches?.length ?? 0'), 0);
  await choose('Import v55 appearance', appearance);
  await waitFor('document.body.innerText.includes("Appearance imported.")');
  assert.equal(await evaluate('window.fixtureAppearancePatches.length'), 1);
  assert.deepEqual(await evaluate('Object.keys(window.fixtureAppearancePatches[0]).sort()'),
    ['autoLightFrom', 'autoTheme', 'fonts', 'secondaryAccent', 'theme', 'themePreset']);
  await waitFor('document.querySelector(\'[aria-label="Accent hex value"]\')?.value === "#abcdef"');
  await waitFor('document.querySelector(\'[aria-label="Light theme"]\')?.checked');
  await click('Keyboard');
  await waitFor(`document.querySelector('[aria-label="New chat shortcut"]')?.value === 'Ctrl+Shift+N'`);
  await click('General');
  const name = 'document.querySelector(\'[placeholder="What to call you"]\')';
  const pronouns = 'document.querySelector(\'[placeholder="they/them"]\')';
  const profileButton = button('Import v55 profile');
  await waitFor(`${name}?.value === 'Next profile' && !(${profileButton}).disabled`);
  await evaluate(`(() => {
    const input = ${name};
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, 'Unsaved profile');
    input.dispatchEvent(new InputEvent('input', { bubbles: true }));
  })()`);
  await waitFor(`(${profileButton}).disabled`);
  await click('Undo');
  await waitFor(`${name}.value === 'Next profile'`);

  for (const [selected, expected] of JSON.parse(rejectedProfiles)) {
    await choose('Import v55 profile', selected);
    await waitFor(`document.querySelector('[role="alert"]')?.textContent.includes(${JSON.stringify(expected)})`);
    assert.equal(await evaluate('window.fixtureProfilePatches?.length ?? 0'), 0);
    assert.equal(await evaluate(`${name}.value`), 'Next profile');
  }
  await choose('Import v55 profile', profile);
  await waitFor(`document.body.innerText.includes('v55 profile imported.') && ${name}.value === 'Zoë 🐚'`);
  assert.equal(await evaluate(`${pronouns}.value`), 'they/them');
  assert.deepEqual(await evaluate('window.fixtureProfilePatches'), [{ name: 'Zoë 🐚', about: 'First line\r\nSecond line' }]);
  await choose('Import v55 profile', clearProfile);
  await waitFor(`document.body.innerText.includes('v55 profile imported.') && ${pronouns}.value === ''`);
  assert.deepEqual(await evaluate('window.fixtureProfilePatches[1]'), { pronouns: '' });
  console.log('Settings file choosers applied v55 desktop, appearance, and profile fields through the production renderer.');
} finally {
  socket.close();
}
