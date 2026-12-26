import assert from 'node:assert/strict';
import { readFile, stat, writeFile } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';

const [debugUrl, origin, owner, marker, prefix, privateReasoning, continued, cancelledNote, sentNote, surface] = process.argv.slice(2);
const socket = new WebSocket(debugUrl);
await new Promise((resolve, reject) => {
  socket.addEventListener('open', resolve, { once: true });
  socket.addEventListener('error', reject, { once: true });
});
let id = 0;
const pending = new Map();
socket.addEventListener('message', ({ data }) => {
  const reply = JSON.parse(data);
  pending.get(reply.id)?.(reply);
  pending.delete(reply.id);
});

async function command(method, params = {}) {
  const requestId = ++id;
  const waiting = new Promise((resolve) => pending.set(requestId, resolve));
  socket.send(JSON.stringify({ id: requestId, method, params }));
  const reply = await waiting;
  assert(!reply.error && !reply.result?.exceptionDetails, JSON.stringify(reply));
  return reply.result;
}

async function evaluate(expression, awaitPromise = false) {
  return (await command('Runtime.evaluate', { expression, returnByValue: true, awaitPromise })).result.value;
}

async function wait(expression, awaitPromise = false) {
  const deadline = Date.now() + 12_000;
  do {
    const result = await evaluate(expression, awaitPromise);
    if (result) return result;
    await delay(75);
  } while (Date.now() < deadline);
  throw new Error(`Timed out waiting for ${expression}\n${await evaluate('document.body?.innerText')}`);
}

const stop = 'document.querySelector(\'button[aria-label="Stop generating"]\')';
const queue = 'document.querySelector(\'button[aria-label="Queue steer"]\')';
const cancelSteer = 'document.querySelector(\'button[title="Discard it"]\')';
const steerNow = 'document.querySelector(\'button[title="Interrupt the model and send this now"]\')';
// A second copy in a sidebar or stale pane must not mask a lost or duplicated delta.
const exactlyOnce = text => `([...document.querySelectorAll('article[aria-label$=" response"]')]
  .at(-1)?.textContent ?? '').split(${JSON.stringify(text)}).length === 2`;
const visible = exactlyOnce(prefix);
const snapshot = () => evaluate('window.electronAPI.chat.remoteTurns()', true);
const steeringReceipt = (note, status) =>
  `[...document.querySelectorAll('aside[aria-label="Your steering note"]')].some(row =>
    row.innerText.includes(${JSON.stringify(note)}) && row.innerText.includes(${JSON.stringify(status)}))`;

async function click(selector) {
  const position = await evaluate(`{
    const button = ${selector};
    button.scrollIntoView({ block: 'nearest' });
    const bounds = button.getBoundingClientRect();
    ({ x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 });
  }`);
  await command('Input.dispatchMouseEvent', { type: 'mouseMoved', ...position });
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...position });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...position });
}

async function queueNote(note) {
  await evaluate('document.querySelector(\'textarea[placeholder^="Steer the model"]\').focus()');
  await command('Input.insertText', { text: note });
  await wait(`Boolean(${queue})`);
  await click(queue);
  await wait(`Boolean(${cancelSteer}) && document.body.innerText.includes(${JSON.stringify(note)})`);
}

try {
  await command('Page.enable');
  await command('Page.navigate', { url: surface === 'legacy' ? new URL('?surface=legacy', origin).href : origin });
  await wait('Boolean(window.electronAPI?.chat?.remoteTurns)');
  assert.deepEqual(await snapshot(), { revision: 0, turns: [] });
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `
      Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });
      const fetchBridge = window.fetch.bind(window);
      window.fetch = async (input, options) => {
        const reply = await fetchBridge(input, options);
        if (input === '/api/bridge' && typeof options?.body === 'string') {
          const { channel, args } = JSON.parse(options.body);
          if (channel === 'chat:renderer-ready' && (await reply.clone().json()).result === true) {
            window.fixtureRegisteredPage = args[1];
          }
        }
        return reply;
      };
    `,
  });
  await command('Page.reload');
  await wait('Boolean(window.__antimatterWindowAuthority && document.querySelector(\'button[aria-label="Send message"]\'))');
  assert.equal(await evaluate(`Boolean(document.querySelector('button[aria-label="Arrangements (ctrl-shift-K)"]'))`), surface === 'lambda');
  const empty = await snapshot();
  assert.deepEqual(empty.turns, []);
  await writeFile(marker, '');

  await wait(`Boolean(${stop}) && ${visible}`);
  assert.equal(await evaluate(`document.body.innerText.includes(${JSON.stringify(privateReasoning)})`), false);
  const active = await snapshot();
  assert(active.revision > empty.revision);
  assert.equal(active.turns.length, 1);
  assert(active.turns[0].startedAt > 0);
  assert.deepEqual({ ...active.turns[0], startedAt: 0 }, {
    threadId: 'owned', runId: 'paired-run', responseMessageId: 'paired-answer', providerId: 'paired-source',
    modelId: 'test-model', sourceName: 'Disposable paired source', startedAt: 0,
  });

  // A newly mounted renderer recovers an already active remote turn before any further input.
  await evaluate('window.fixtureOldDocument = true');
  await command('Page.reload');
  await wait(`!window.fixtureOldDocument && Boolean(${stop}) && ${visible}`);
  assert.deepEqual(await snapshot(), active);

  const registeredPage = await wait('window.fixtureRegisteredPage');
  await writeFile(`${marker}.page`, registeredPage);

  const checkedBy = Date.now() + 8000;
  while (!(await stat(`${marker}.checked`).catch(() => null))) {
    assert(Date.now() < checkedBy, 'Desktop-authority checks did not finish');
    await delay(50);
  }
  const voiceNote = await readFile(`${marker}.voice`, 'utf8').catch(() => '');
  const scope = { threadId: 'owned', responseMessageId: 'paired-answer', noteId: '' };
  if (voiceNote) {
    scope.noteId = voiceNote;
    assert.equal(await evaluate(`window.electronAPI.chat.steer('paired-run', '', true, ${JSON.stringify(scope)})`, true), true);
  } else {
    await queueNote(cancelledNote);
    await click(cancelSteer);
    await wait(`!${cancelSteer} && ${steeringReceipt(cancelledNote, 'Cancelled before delivery')}`);
    scope.noteId = await wait(`window.electronAPI.chat.remoteTurns().then(({ turns }) => {
      const steering = turns[0]?.steering;
      return steering?.state === 'discarded' && steering.id;
    })`, true);
    await queueNote(sentNote);
    assert.equal(await evaluate(`window.electronAPI.chat.unsteer('paired-run', ${JSON.stringify(scope)})`, true), false);
    assert.equal(await evaluate(`window.electronAPI.chat.steer('paired-run', '', true, ${JSON.stringify(scope)})`, true), false);
    await wait(`Boolean(${steerNow})`);
    await click(steerNow);
    await wait(steeringReceipt(sentNote, 'Added to agent context'));
  }
  const steered = await snapshot();
  assert.equal(steered.turns[0].steering.state, 'delivered');
  assert(!JSON.stringify(steered).includes(sentNote));
  await wait(`${exactlyOnce(continued)} && Boolean(${stop})`);
  await click(stop);
  await wait(`!${stop} && ${visible}`);
  const finished = await snapshot();
  assert(finished.revision > active.revision);
  assert.deepEqual(finished.turns, []);
  assert.equal(finished.finished.runId, 'paired-run');
  assert.equal(finished.finished.failed, false);
  assert(finished.finished.finishedAt >= active.turns[0].startedAt);
  if (!voiceNote) {
    await evaluate('window.fixtureOldDocument = true');
    await command('Page.reload');
    await wait(`!window.fixtureOldDocument && ${visible} && ${exactlyOnce(continued)} && ${steeringReceipt(sentNote, 'Added to agent context')}`);
    await wait(steeringReceipt(cancelledNote, 'Cancelled before delivery'));
    assert.equal(await evaluate(`document.querySelectorAll('aside[aria-label="Your steering note"]').length`), 2);
  }
  console.log('The desktop renderer restored a paired reply and used the ordinary composer to queue, cancel, deliver and stop.');
} finally {
  socket.close();
}
