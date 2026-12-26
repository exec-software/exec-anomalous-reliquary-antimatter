import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, origin, encodedFixture] = process.argv.slice(2);
const fixture = JSON.parse(encodedFixture);
const socket = new WebSocket(debuggerUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let sequence = 0;
const pending = new Map();
socket.addEventListener('message', ({ data }) => {
  const reply = JSON.parse(data);
  pending.get(reply.id)?.(reply);
  pending.delete(reply.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const result = new Promise(resolve => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const reply = await result;
  assert(!reply.error && !reply.result?.exceptionDetails, JSON.stringify(reply));
  return reply.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;
}

async function wait(expression) {
  const deadline = Date.now() + 15000;
  do {
    const value = await evaluate(expression);
    if (value) return value;
    await delay(50);
  } while (Date.now() < deadline);
  throw new Error(`Timed out waiting for ${expression}\n${await evaluate('document.body?.innerText')}`);
}

const selector = css => `document.querySelector(${JSON.stringify(css)})`;
const button = label => `[...document.querySelectorAll('button')].find(control => control.getClientRects().length
  && (control.getAttribute('aria-label') === ${JSON.stringify(label)} || control.textContent.trim() === ${JSON.stringify(label)}))`;
const chooser = `[...document.querySelectorAll('#settings-content-servers h4')].find(heading =>
  heading.textContent === 'Switch backend')?.closest('section')`;
const row = name => `[...((${chooser})?.querySelectorAll('li') ?? [])].find(row =>
  row.textContent.startsWith(${JSON.stringify(name)}))`;
const selected = name => `(${row(name)})?.querySelector('button')?.textContent.trim() === 'Active'`;

async function click(target) {
  const position = await wait(`(async () => {
    const control = ${target};
    if (!control?.getClientRects().length || control.disabled) return null;
    control.scrollIntoView({ block: 'center' });
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const box = control.getBoundingClientRect();
    const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    return control.contains(document.elementFromPoint(point.x, point.y)) ? point : null;
  })()`);
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...position });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...position });
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(fixture.owner)} });`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
  const composer = selector('textarea[placeholder^="Write a message"]');
  await wait(`Boolean(${composer})`);
  await evaluate('window.dispatchEvent(new KeyboardEvent("keydown", { key: ",", ctrlKey: true }))');
  await click(button('Models'));
  await click(selector('#settings-detail-servers > button'));
  await wait(`document.querySelectorAll('#settings-content-servers article').length === 2`);
  if (fixture.baseline) {
    assert.equal(await evaluate(`Boolean(${chooser})`), false);
  } else {
    await wait(selected(fixture.beholdd));
    assert.equal(await evaluate(`(${chooser}).querySelectorAll('li').length`), 2);
    assert.equal(await evaluate(`Boolean(${row('Unrelated endpoint')})`), false);
    await click(`(${row(fixture.vulkan)})?.querySelector('button')`);
    await wait(selected(fixture.vulkan));
    assert.deepEqual(await evaluate('window.electronAPI.model.get()'), fixture.selected);
    const before = await evaluate('window.electronAPI.inferenceServers.list()');
    assert(before.find(engine => engine.id === fixture.original.providerId).running);
    assert(!before.find(engine => engine.id === fixture.selected.providerId).running);
    await click(button('Done'));
    await wait(`Boolean(${composer})`);
    await evaluate(`(${composer}).focus()`);
    await command('Input.insertText', { text: fixture.prompt });
    await click(button('Send message'));
    await wait('document.body?.innerText.includes("Vulkan fixture streamed")');
  }
} finally {
  socket.close();
}
