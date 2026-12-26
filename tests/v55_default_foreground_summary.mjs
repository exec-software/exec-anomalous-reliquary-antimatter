import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, origin, owner, profileId] = process.argv.slice(2);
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
  const result = new Promise(resolve => pending.set(id, resolve));
  socket.send(JSON.stringify({ id, method, params }));
  const reply = await result;
  assert(!reply.error && !reply.result?.exceptionDetails, `Browser command failed: ${method}`);
  return reply.result;
}

async function evaluate(expression) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, userGesture: true, awaitPromise: true })).result.value;
}

async function waitFor(expression) {
  for (let retry = 0; retry < 200; retry += 1) {
    if (await evaluate(`Promise.resolve(${expression}).then(Boolean)`)) return;
    await delay(45);
  }
  throw new Error(`Renderer did not reach ${expression}`);
}

const button = label => `[...document.querySelectorAll('button')].find(node =>
  node.getClientRects().length && (node.textContent.trim() === ${JSON.stringify(label)} ||
    node.getAttribute('aria-label') === ${JSON.stringify(label)}))`;
const compaction = 'document.querySelector(\'select[aria-label="Profile compaction"]\')';
const instruction = 'document.querySelector(\'textarea[aria-label="Profile instructions"]\')';

async function click(target) {
  await waitFor(`(${target}) && !(${target}).disabled`);
  await evaluate(`(${target}).click()`);
}

async function selected(label) {
  await waitFor(`(${compaction})?.selectedOptions[0]?.textContent.trim() === ${JSON.stringify(label)}`);
}

const legacy = { name: 'default', description: 'Previous renderer draft', instructions: '', context: '2048',
  output: '96', calls: '', thinking: 'default', compaction: 'summarize', nodes: '', runtimeEnabled: false,
  runtimeContext: '32768', parallel: '1', modelPath: '' };
const draftKey = 'antimatter.form-draft.model-profile:hosted-chat:hosted-test-model:workload:' + profileId;

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });
      localStorage.setItem(${JSON.stringify(draftKey)}, ${JSON.stringify(JSON.stringify(legacy))});`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', origin).href });
  await click('document.querySelector(\'button[title$="Open Model Library"]\')');
  await click(button('Expand Fixture default Chat'));
  await click(button('Profile default on hosted-chat'));
  await selected('Summarize older text (default)');
  await evaluate(`(${instruction}).focus()`);
  await command('Input.insertText', { text: 'An unrelated edit preserves the default.' });
  await click(button('Save profile'));
  await waitFor(`(${button('Save profile')})?.disabled`);
  await selected('Summarize older text (default)');
  await click(button('Copy profile'));
  await click(button('Profile default copy on hosted-chat'));
  await selected('Summarize older text (default)');
  await evaluate(`(() => {
    const select = ${compaction};
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(select, 'summarize');
    select.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await selected('Keep history');
  await click(button('Save profile'));
  await waitFor(`(${button('Save profile')})?.disabled`);
  await click(button('Profile summarize on hosted-chat'));
  await selected('Keep history');
  await click(button('Profile drop on hosted-chat'));
  await selected('Drop older turns');
  await click(button('Profile summarize-text on hosted-chat'));
  await selected('Summarize older text');
  await click(button('Profile default on no-key'));
  await selected('Keep history (default)');
  console.log('Model Library preserved the inherited default through editing and copying, and saved an explicit Keep history choice.');
} finally {
  socket.close();
}
