import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner] = process.argv.slice(2);
const socket = new WebSocket(debuggerUrl);
const pending = new Map();
let sequence = 0;

await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});

socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  pending.get(message.id)?.(message);
  pending.delete(message.id);
});

async function command(method, params = {}) {
  const id = ++sequence;
  const response = new Promise((resolve) => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const message = await response;
  assert(!message.error && !message.result?.exceptionDetails,
    `${method}: ${JSON.stringify(message.error ?? message.result?.exceptionDetails)}`);
  return message.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true, userGesture: true,
  })).result.value;
}

async function waitFor(expression) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const result = await evaluate(expression);
    if (result) return result;
    await delay(75);
  }
  throw new Error(`Desktop did not reach ${expression}. Visible text: ${await evaluate('document.body.innerText.slice(0,600)')}`);
}

const lambda = 'document.querySelector(\'button[aria-label="Arrangements (ctrl-shift-K)"]\')';
const settings = 'document.querySelector(\'button[aria-label="Settings"]\')';
const byText = label => `[...document.querySelectorAll('button')].find(el =>
  el.getClientRects().length && el.innerText.trim().startsWith(${JSON.stringify(label)}))`;
async function click(selector) {
  await waitFor(`Boolean(${selector})`);
  await evaluate(`(${selector}).click()`);
}

async function press(key, code, windowsVirtualKeyCode, modifiers = 0) {
  const event = {key, code, windowsVirtualKeyCode, modifiers};
  await command('Input.dispatchKeyEvent', {...event, type: 'rawKeyDown'});
  await command('Input.dispatchKeyEvent', {...event, type: 'keyUp'});
}

async function keyboard(message) {
  const stage = `document.querySelector('[data-lam-stage]')`;
  const title = `document.querySelector('[data-lam-card="d-conversations"] button[aria-current="true"]')`;
  await waitFor(`Boolean(${title})`);
  await evaluate(`(${title}).focus()`);
  await press('F', 'KeyF', 70, 10); // Ctrl+Shift+F on a card reached without the mouse.
  await waitFor(`(${stage})?.contains(${title})`);
  const originalTitle = await evaluate(`(${title}).textContent`);
  await evaluate(`(${title}).focus()`);
  await press('F2', 'F2', 113);
  const rename = `document.querySelector('input[aria-label="Rename conversation"]')`;
  await waitFor(`document.activeElement === ${rename}`);
  await evaluate(`(${rename}).select()`);
  await command('Input.insertText', {text: 'cancel this rename'});
  await press('Escape', 'Escape', 27);
  await waitFor(`(${stage})?.contains(${title}) && document.activeElement === ${title}`);
  assert.equal(await evaluate(`(${title}).textContent`), originalTitle);
  await press('Escape', 'Escape', 27);
  await waitFor(`!${stage} && Boolean(${title})`);

  // Unstaging put a real edit on the desktop history. Undoing text must leave it there.
  await evaluate(`(${message}).focus()`);
  await command('Input.insertText', {text: 'edit this'});
  await waitFor(`(${message}).value === 'edit this'`);
  await press('z', 'KeyZ', 90, 2);
  await waitFor(`(${message}).value === '' && !${stage}`);
  await press('Z', 'KeyZ', 90, 10);
  await waitFor(`(${message}).value === 'edit this' && !${stage}`);
  await evaluate(`(${message}).blur()`);
  await press('z', 'KeyZ', 90, 2);
  await waitFor(`(${stage})?.contains(${title})`);
  await press('Z', 'KeyZ', 90, 10);
  await waitFor(`!${stage} && (${message}).value === 'edit this'`);
  await evaluate(`(${message}).select()`);
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', {value: ${JSON.stringify(owner)}})`,
  });
  await command('Page.navigate', {url: pageUrl});
  await waitFor(`Boolean(${lambda})`);
  assert.equal(await evaluate("document.querySelectorAll('.lam-window-grip, .lam-window-keys').length"), 0);
  assert.equal(await evaluate('window.electronAPI.lambdaBackground.get().then(b => b.source)'), 'none');
  assert.equal(await evaluate(`window.electronAPI.lambdaBackground.set({source:'web',url:'file:///unavailable'})
    .then(() => false, () => true)`), true);
  const message = 'document.querySelector(\'textarea[aria-label="Message"]\')';
  await waitFor(`(${message})?.disabled === false`);
  await keyboard(message);
  await evaluate(`window.lambdaSwitchCheck = true; (${message}).focus()`);
  await command('Input.insertText', {text: 'Unsent λ draft'});
  await waitFor(`(${message})?.value === 'Unsent λ draft'`);
  await click(settings);
  const panel = 'document.querySelector(\'[role="region"][aria-label="Settings"]\')';
  const dark = `(${panel})?.querySelector('input[type=radio]')`;
  await click(`(${panel})?.querySelectorAll('input[type=radio]')[1]`);
  await waitFor(`(${dark})?.checked === false`);
  await click(`[...(${panel}).querySelectorAll('button')].find(b => b.innerText.startsWith('Switch to the classic interface'))`);
  await waitFor(`!(${lambda}) && Boolean(${byText('Settings')})`);
  await waitFor(`window.lambdaSwitchCheck && (${message})?.value === 'Unsent λ draft'`);
  await click(byText('Settings'));
  await click(byText('Switch to Lambda'));
  await waitFor(`Boolean(${lambda})`);
  await waitFor(`window.lambdaSwitchCheck && (${message})?.value === 'Unsent λ draft'`);
  await waitFor(`(${dark})?.checked === false`);
  await click(`(${panel})?.closest('[data-lam-card-frame]')?.querySelector('button[aria-label="Remove"]')`);
  await waitFor(`!(${panel})`);
  await click(`document.querySelector('button[aria-label="Send message"]')`);
  const progress = `document.querySelector('[role="progressbar"][aria-label="Prompt processing"]')`;
  await waitFor(`(${progress})?.getAttribute('aria-valuenow') === '37'`);
  assert.equal(await evaluate(`(${progress}).getAttribute('aria-valuemax')`), '100');
  assert.equal(await evaluate(`(${progress}).parentElement.textContent.includes('12 reused · 25 newly processed')`), true);
  assert.equal(await evaluate("document.body.innerText.includes('Stream begins')"), false);
  await waitFor("document.body.innerText.includes('Stream begins')");
  await waitFor(`!${progress}`);
  await click(settings);
  await click(`[...(${panel}).querySelectorAll('button')].find(b => b.innerText.startsWith('Switch to the classic interface'))`);
  await waitFor(`!(${lambda}) && document.body.innerText.includes('63 · finished')`);
  await click(byText('Settings'));
  await click(byText('Switch to Lambda'));
  await waitFor(`Boolean(${lambda}) && document.body.innerText.includes('63 · finished')`);
  await waitFor(`window.electronAPI.conversations.load().then(s => s.threads[0].messages.at(-1)?.content.endsWith('63 · finished'))`);
  await command('Page.navigate', {url: pageUrl + '?surface=legacy'});
  await waitFor(`!(${lambda}) && Boolean(${byText('Settings')})`);
  // The native host requests client decoration before the first draggable
  // rectangle exists. The toolbar may scroll, but the grip and keys must stay put.
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: "Object.defineProperty(window, '__antimatterClientChrome', {value: true})",
  });
  await command('Emulation.setDeviceMetricsOverride', {width: 470, height: 680, deviceScaleFactor: 1, mobile: false});
  await command('Page.navigate', {url: pageUrl});
  await waitFor(`Boolean(${lambda})`);
  const grip = '.lam-window-grip[data-nil-webview-region="drag"]';
  await waitFor(`Boolean(document.querySelector('.lam-window-corner ${grip}'))`);
  assert.equal(await evaluate(`Boolean((${lambda}).closest('header').querySelector('[data-nil-webview-region="drag"]'))`), false);
  await press('D', 'KeyD', 68, 10); // Clearing the surface replaces the bar card with a title bar.
  await waitFor(`Boolean(document.querySelector('header ${grip}')) && !document.querySelector('.lam-window-corner')`);
  const toolbar = await evaluate(`(() => {
    const grip = document.querySelector('.lam-window-grip');
    const keys = document.querySelector('[aria-label="Window controls"][data-nil-webview-region="no-drag"]');
    const viewport = (${lambda}).parentElement;
    const before = [grip, keys].map(e => e.getBoundingClientRect().x);
    viewport.scrollLeft = viewport.scrollWidth;
    return { scrolled: viewport.scrollLeft > 0, controls: keys.querySelectorAll('button').length,
      fixed: [grip, keys].every((e, i) => {
        const box = e.getBoundingClientRect();
        return box.width > 0 && box.left >= 0 && box.right <= innerWidth && box.x === before[i];
      }) };
  })()`);
  assert.deepEqual(toolbar, { scrolled: true, controls: 4, fixed: true });
  await press('D', 'KeyD', 68, 10);
  await waitFor(`Boolean(document.querySelector('.lam-window-corner ${grip}'))`);
  console.log('Lambda keyboard focus and history, Settings round trip, draft and streaming continuity, background checks, one-launch recovery and narrow title bar passed.');
} finally {
  socket.close();
}
