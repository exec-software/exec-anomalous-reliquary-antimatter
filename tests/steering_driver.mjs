import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

export async function openRenderer(debugUrl) {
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
  return { socket, command, evaluate, wait, click };
}
