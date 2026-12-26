import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, origin, encodedFixture] = process.argv.slice(2);
const fixture = JSON.parse(encodedFixture);
const label = 'Custom Zen model';
const socket = new WebSocket(debuggerUrl);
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
  const result = new Promise(resolve => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const reply = await result;
  assert(!reply.error && !reply.result?.exceptionDetails, JSON.stringify(reply));
  return reply.result;
}

async function evaluate(expression, awaitPromise = false) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise })).result.value;
}

async function wait(expression, awaitPromise = false) {
  const deadline = Date.now() + 12000;
  do {
    const value = await evaluate(expression, awaitPromise);
    if (value) return value;
    await delay(45);
  } while (Date.now() < deadline);
  throw new Error(`Timed out waiting for ${expression}\n${await evaluate('document.body?.innerText')}`);
}

const locate = selector => `document.querySelector(${JSON.stringify(selector)})`;
const button = (name, scope = 'document') => `[...((${scope})?.querySelectorAll('button') ?? [])].find(control =>
  control.getClientRects().length && (control.getAttribute('aria-label') === ${JSON.stringify(name)}
  || control.textContent.trim() === ${JSON.stringify(name)}))`;
const shows = text => `document.body?.innerText.includes(${JSON.stringify(text)})`;

async function click(target) {
  const location = await wait(`(async () => {
    const control = ${target};
    if (!control?.getClientRects().length || control.disabled) return null;
    control.scrollIntoView({ block: 'center', behavior: 'instant' });
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const box = control.getBoundingClientRect();
    const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    return control.contains(document.elementFromPoint(point.x, point.y)) ? point : null;
  })()`, true);
  await command('Input.dispatchMouseEvent', { type: 'mouseMoved', ...location });
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...location });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...location });
}

async function fill(selector, text) {
  const target = locate(selector);
  await wait(`Boolean((${target})?.getClientRects().length)`);
  await evaluate(`(() => {
    const field = ${target}; field.focus(); field.select();
  })()`);
  await command('Input.insertText', { text });
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(fixture.owner)} });`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
  await click(locate('button[title$="Open Model Library"]'));
  await click(button('Manage connections'));
  const form = locate('#settings-add-source');
  const formToggle = locate('button[aria-controls="settings-add-source"]');
  await wait(`Boolean(${formToggle})`);
  if (await evaluate(`(${formToggle}).getAttribute('aria-expanded') === 'false'`)) await click(formToggle);
  const preset = `[...(${form}).querySelectorAll('button[aria-pressed]')].find(control =>
    control.querySelector('span span')?.textContent === ${JSON.stringify(fixture.preset)})`;
  await click(preset);
  const endpoint = '#settings-add-source input[placeholder="http://127.0.0.1:6768/v1"]';
  await wait(`(${preset})?.getAttribute('aria-pressed') === 'true'`);
  assert.equal(await evaluate(`(${locate(endpoint)}).value`), 'https://opencode.ai/zen/v1');
  assert.equal(await evaluate(`(${button('Add source', form)}).disabled`), true);
  // Selecting the preset sets its default URL. Test the connection only after replacing that URL.
  await fill(endpoint, fixture.endpoint);
  await fill('input[placeholder="OpenCode Zen key"]', fixture.key);
  assert.equal(await evaluate(`(${locate(endpoint)}).value`), fixture.endpoint);
  await click(button('Test connection', form));
  await wait(shows('Connection verified'));
  for (const id of fixture.listed) assert.equal(await evaluate(shows(id)), false);
  await click(button('Add source', form));
  await wait(`(${formToggle}).getAttribute('aria-expanded') === 'false'`);

  await click(locate('#library-tab-sources'));
  await click(button('Declare model'));
  const declaration = locate('section:has(input[placeholder="provider/model-id"])');
  const source = `(${declaration})?.querySelector('select')`;
  await wait(`(${source})?.options.length === 2`);
  assert.equal(await evaluate(`(${source}).options[1].textContent`), fixture.preset);
  await evaluate(`(${source}).focus()`);
  await command('Input.dispatchKeyEvent', { type: 'keyDown', key: 'End', code: 'End', windowsVirtualKeyCode: 35 });
  await command('Input.dispatchKeyEvent', { type: 'keyUp', key: 'End', code: 'End', windowsVirtualKeyCode: 35 });
  await wait(`(${source}).selectedOptions[0].textContent === ${JSON.stringify(fixture.preset)}`);
  await fill('input[placeholder="provider/model-id"]', fixture.model);
  await fill('input[placeholder="Defaults to model id"]', label);
  await click(button('Declare model', declaration));
  await wait(`!(${locate('input[placeholder="provider/model-id"]')})`);
  await click(locate('#library-tab-models'));
  await click(button(`Open ${label}`));
  await click(button('Use profile'));

  await wait(`document.querySelector('button[title$="Open Model Library"]')?.textContent.trim() === ${JSON.stringify(label)}`);
  await fill('textarea[placeholder^="Write a message"]', fixture.prompt);
  await click(button('Send message'));
  await wait(shows(fixture.reply));
  await wait(shows('A different model answered'));
  await wait(shows(`The source answered with ${fixture.served}. This conversation requested ${fixture.model}.`));
  await wait(`Boolean(${button('Send message')})`);
} finally {
  socket.close();
}
