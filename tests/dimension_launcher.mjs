import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner, phase, prompt, draft] = process.argv.slice(2);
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

const message = `document.querySelector('textarea[aria-label="Message"]')`;
const launcher = `document.querySelector('section[aria-label="Launcher"]')`;
const card = id => `document.querySelector('[data-lam-card="${id}"]')`;
const visible = element => `Boolean((${element})?.getClientRects().length)`;
const transcript = id => `${visible(card(id))} && (${card(id)}).innerText.includes(${JSON.stringify(prompt)})`;

async function chord(key, shift = false) {
  const event = { key, code: 'Key' + key.toUpperCase(), windowsVirtualKeyCode: key.toUpperCase().charCodeAt(0),
    modifiers: shift ? 10 : 2 };
  await command('Input.dispatchKeyEvent', { ...event, type: 'rawKeyDown' });
  await command('Input.dispatchKeyEvent', { ...event, type: 'keyUp' });
}

async function click(expression) {
  await waitFor(visible(expression));
  const position = await evaluate(`(async () => {
    const button = ${expression};
    button.scrollIntoView({block:'center'});
    await new Promise(requestAnimationFrame);
    const box = button.getBoundingClientRect();
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    if (!button.contains(document.elementFromPoint(x, y))) throw new Error('Control is obscured');
    return { x, y };
  })()`);
  await command('Input.dispatchMouseEvent', { type: 'mouseMoved', ...position });
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', ...position, button: 'left', clickCount: 1 });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', ...position, button: 'left', clickCount: 1 });
}

async function openView(title) {
  await chord('o');
  const search = `(${launcher})?.querySelector('header input')`;
  await waitFor(visible(search));
  await evaluate(`(${search}).select()`);
  await command('Input.insertText', {text: title});
  const pack = `[...(${launcher}).querySelectorAll('article')].find(item =>
    item.querySelector('header button')?.textContent.trim() === 'Antimatter Next')`;
  await waitFor(`Boolean(${pack})`);
  await click(`[...(${pack}).querySelectorAll('li button')].find(item =>
    item.firstElementChild?.textContent.trim() === ${JSON.stringify(title)})`);
  await waitFor(`!${launcher}`);
}

async function checkDesk() {
  await waitFor(transcript('d-transcript'));
  await waitFor(`${visible(card('d-conversations'))} && ${visible(card('d-composer'))} && (${message})?.disabled === false`);
}

async function checkPorts() {
  await checkDesk();
  const sent = `(${card('sent-note')})?.querySelector('textarea')`;
  const reply = `(${card('reply-note')})?.querySelector('textarea')`;
  const offer = `document.querySelector('[aria-label="Incoming text"]')`;
  const finished = 'Stream begins' + Array.from({length: 64}, (_, i) => ' · ' + i).join('') + ' · finished';
  await waitFor(`(${sent})?.value === '' && (${reply})?.value === '' && !${offer}`);
  if (phase === 'reopen') {
    assert.equal(await evaluate(`(${message}).value`), draft + '\n\n' + finished);
    return;
  }
  await evaluate(`(${message}).select()`);
  await command('Input.insertText', {text: 'Unsent λ draft'});
  await click(`document.querySelector('button[aria-label="Send message"]')`);
  await waitFor(`(${sent}).value === 'Unsent λ draft' && document.body.innerText.includes('Stream begins')`);
  assert.equal(await evaluate(`(${reply}).value === '' && !${offer}`), true, 'partial answer leaked');
  await waitFor(`(${reply}).value === ${JSON.stringify(finished)} && Boolean(${offer})`);
  await waitFor(`(${card('outbound')})?.innerText.includes('Private chat stays on this desktop.')`);
  assert.equal(await evaluate(`(${message}).value`), '');
  await evaluate(`(${message}).focus()`);
  await command('Input.insertText', {text: draft});
  await waitFor(`(() => {
    const button = (${offer})?.querySelector('button');
    if (!button) return false;
    const box = button.getBoundingClientRect();
    return button.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
  })()`);
  await click(`(${offer}).querySelector('button')`);
  await waitFor(`!${offer} && (${message}).value === ${JSON.stringify(draft + '\n\n' + finished)}`);
  const stored = `window.electronAPI.conversations.load().then(s => s.drafts['dimension-launcher']?.text)`;
  await waitFor(`${stored}.then(text => text === ${JSON.stringify(draft + '\n\n' + finished)})`);
  await click(`[...(${card('d-conversations')}).querySelectorAll('button')].find(b => b.innerText.trim().toLowerCase() === 'new conversation')`);
  await waitFor(`(${sent}).value === '' && (${reply}).value === '' && (${message})?.value === '' && !${offer}`);
  await click(`[...(${card('d-conversations')}).querySelectorAll('button[title^="Open it"]')].find(b => !b.hasAttribute('aria-current'))`);
  await waitFor(`(${message})?.value === ${JSON.stringify(draft + '\n\n' + finished)} && (${reply}).value === '' && !${offer}`);
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', {value: ${JSON.stringify(owner)}})`,
  });
  await command('Page.navigate', {url: pageUrl});
  if (phase === 'ports' || phase === 'reopen') {
    await checkPorts();
  } else {
    if (phase === 'open') {
      await checkDesk();
      await evaluate(`(${message}).focus()`);
      await command('Input.insertText', {text: draft});
      await waitFor(`(${message}).value === ${JSON.stringify(draft)}`);
      await openView('Chat');
      await waitFor(transcript('co.antimatter.next.chat-transcript'));
      await waitFor(`${visible(card('co.antimatter.next.chat-composer'))} && (${message})?.value === ${JSON.stringify(draft)}`);
      assert.equal(await evaluate(visible(card('d-conversations'))), false);
      await openView('Focus');
    }
    await waitFor(transcript('co.antimatter.next.focus-transcript'));
    assert.equal(await evaluate(`Boolean(${message} || ${card('d-conversations')})`), false);
    if (phase === 'restore') {
      await chord('K', true);
      await click(`document.querySelector('button[title="Open Desk"]')`);
      await checkDesk();
      assert.equal(await evaluate(`(${message}).value`), draft);
    }
  }
} finally {
  socket.close();
}
