import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';

const [debuggerUrl, pageUrl, owner, input] = process.argv.slice(2);
const fixture = JSON.parse(input);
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
    await delay(60);
  }
  throw new Error(`The image editor did not reach ${expression}`);
}

const query = (selector) => `document.querySelector(${JSON.stringify(selector)})`;
const label = (role, name) => query(`${role}[aria-label="${name}"]`);
const dialog = query('dialog[open]');
const editorCanvas = label('canvas', 'Image markup canvas');
const composer = label('textarea', 'Message');
const draft = (thread) => `(await window.electronAPI.conversations.load()).drafts?.[${JSON.stringify(thread)}]`;
const buttonText = (parent, name) => `[...(${parent})?.querySelectorAll('button') ?? []].find(button =>
  button.textContent.trim() === ${JSON.stringify(name)})`;

async function click(target) {
  await waitFor(`Boolean((${target})?.getClientRects().length && !(${target})?.disabled
    && getComputedStyle(${target}).visibility === 'visible')`);
  await evaluate(`(${target}).click()`);
}

async function type(target, tag, value) {
  await evaluate(`(() => {
    const field = ${target};
    Object.getOwnPropertyDescriptor(${tag}.prototype, 'value').set.call(field, ${JSON.stringify(value)});
    field.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
}

async function openEditor(action, heading) {
  await click(label('button', `Image actions for ${fixture.title}`));
  const toolbar = label('[role="toolbar"]', `Actions for ${fixture.title}`);
  await click(buttonText(toolbar, action));
  await waitFor(`(${dialog})?.querySelector('h2')?.textContent === ${JSON.stringify(heading)}`);
}

async function renderedAsset(id) {
  return evaluate(`(async () => {
    const preview = await window.electronAPI.chatAttachments.imagePreview(${JSON.stringify(id)});
    const image = new Image();
    image.src = preview.dataUrl;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = image.naturalWidth;
    canvas.height = image.naturalHeight;
    const context = canvas.getContext('2d');
    context.drawImage(image, 0, 0);
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let cyan = 0;
    for (let offset = 0; offset < pixels.length; offset += 4) {
      if (pixels[offset] < 60 && pixels[offset + 1] > 175 && pixels[offset + 2] > 195) cyan++;
    }
    return { width: canvas.width, height: canvas.height, cyan };
  })()`);
}

async function selectChat(title) {
  const item = `[...document.querySelectorAll('button, [role="button"]')].find(button =>
    [...button.querySelectorAll('span')].some(label => label.textContent === ${JSON.stringify(title)}))`;
  await click(item);
  await waitFor(`document.querySelector('header h1')?.textContent === ${JSON.stringify(title)}`);
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `(() => {
      Object.defineProperty(window, '__antimatterWindowAuthority', { value: ${JSON.stringify(owner)} });
      let bridge;
      Object.defineProperty(window, 'electronAPI', {
        configurable: true,
        get: () => bridge,
        set(value) {
          bridge = value;
          const subscribe = value.onUpdateRestartRequested;
          value.onUpdateRestartRequested = (callback) => {
            window.imageEditorRestartFixture = callback;
            return subscribe(callback);
          };
        },
      });
    })();`,
  });
  await command('Page.navigate', { url: new URL('?surface=legacy', pageUrl).href });
  await waitFor(`Boolean((${composer}) && (${label('button', `Image actions for ${fixture.title}`)})?.querySelector('img')?.naturalWidth === 64)`);
  await waitFor(`(${label('button', 'Image actions for Workspace figure')})?.querySelector('img')?.naturalHeight === 40`);
  await type(composer, 'HTMLTextAreaElement', fixture.prompt);

  await openEditor('View', 'View image');
  await waitFor(`(${dialog})?.querySelector('img')?.naturalWidth === 64 && (${dialog})?.querySelector('img')?.naturalHeight === 40`);
  await click(label('button', 'Close image dialog'));
  await waitFor(`!(${dialog})`);

  await openEditor('Markup', 'Mark up image');
  await waitFor(`(${editorCanvas})?.width === 64 && (${editorCanvas})?.height === 40`);
  await click(label('button', 'Cyan'));
  const canvas = await evaluate(`(() => {
    const { x, y, width, height } = (${editorCanvas}).getBoundingClientRect();
    return { x, y, width, height };
  })()`);
  const start = { x: canvas.x + canvas.width * .20, y: canvas.y + canvas.height * .25 };
  const end = { x: canvas.x + canvas.width * .75, y: canvas.y + canvas.height * .70 };
  await command('Input.dispatchMouseEvent', { type: 'mousePressed', ...start, button: 'left', buttons: 1, clickCount: 1 });
  await command('Input.dispatchMouseEvent', { type: 'mouseMoved', ...end, button: 'left', buttons: 1 });
  await command('Input.dispatchMouseEvent', { type: 'mouseReleased', ...end, button: 'left', buttons: 0, clickCount: 1 });
  await click(buttonText(dialog, 'Attach copy to draft'));
  await waitFor(`!(${dialog})`);
  const marked = await waitFor(`(async () => (${draft(fixture.thread)})?.attachments?.find(
    item => item.name === 'sealed-raster-marked.png'))()`);
  assert.notEqual(marked.imageAssetId, fixture.asset);
  const markedPixels = await renderedAsset(marked.imageAssetId);
  assert.deepEqual([markedPixels.width, markedPixels.height], [64, 40]);
  assert(markedPixels.cyan > 0, 'the attached result retained the painted stroke');
  assert.deepEqual(await renderedAsset(fixture.asset), { width: 64, height: 40, cyan: 0 });

  await openEditor('Comment', 'Comment on image');
  await waitFor(`Boolean((${dialog})?.querySelector('textarea'))`);
  await type(`(${dialog}).querySelector('textarea')`, 'HTMLTextAreaElement', fixture.comment);
  const restart = await evaluate(`new Promise((resolve, reject) => {
    const updates = window.electronAPI.updates;
    const prepare = updates.restartPrepared;
    const timeout = setTimeout(() => {
      updates.restartPrepared = prepare;
      reject(new Error('The renderer did not respond to the restart request'));
    }, 5000);
    updates.restartPrepared = async (requestId, blockers) => {
      clearTimeout(timeout);
      updates.restartPrepared = prepare;
      resolve({ requestId, blockers });
      return true;
    };
    window.imageEditorRestartFixture({ requestId: 'image-editor-restart', version: '0.0.1' });
  })`);
  assert.deepEqual(restart, {
    requestId: 'image-editor-restart',
    blockers: ['Finish or close the Chat image editor before restarting.'],
  });
  assert.equal(await evaluate(`(${dialog}).querySelector('textarea').value`), fixture.comment);
  await click(buttonText(dialog, 'Add comment to draft'));
  await waitFor(`!(${dialog})`);
  await waitFor(`(${composer})?.value === ${JSON.stringify(`${fixture.prompt}\n\n${fixture.comment}`)}`);

  // The editor returns focus to the composer on the next animation frame.
  // Opening a new toolbar before that handoff would dismiss it on focusin.
  await waitFor(`document.activeElement === (${composer})`);
  await waitFor(`(async () => (${draft(fixture.thread)})?.text === (${composer}).value)()`);
  await openEditor('Resize', 'Resize image');
  const width = `(${dialog}).querySelectorAll('input[type="number"]')[0]`;
  const height = `(${dialog}).querySelectorAll('input[type="number"]')[1]`;
  await waitFor(`(${width})?.value === '64' && (${height})?.value === '40'`);
  await type(width, 'HTMLInputElement', '1921');
  await waitFor(`(${buttonText(dialog, 'Attach copy to draft')})?.disabled`);
  await type(width, 'HTMLInputElement', '32');
  await waitFor(`(${height})?.value === '20'`);
  await click(buttonText(dialog, 'Attach copy to draft'));
  await waitFor(`!(${dialog})`);

  const resized = await waitFor(`(async () => (${draft(fixture.thread)})?.attachments?.find(
    item => item.name === 'sealed-raster-resized.png'))()`);
  assert.deepEqual(await renderedAsset(resized.imageAssetId), { width: 32, height: 20, cyan: 0 });
  await waitFor(`(async () => (${draft(fixture.thread)})?.attachments?.length === 3)()`);

  await selectChat('Unrelated image editor fixture');
  await waitFor(`(${composer})?.value === 'Unrelated private draft.'`);
  assert(!await evaluate(`Boolean((${label('button', 'Remove sealed-raster-marked.png')}))`));

  await selectChat('Image editor fixture');
  // A chat switch renders immediately, while its active ID uses the debounced checkpoint.
  await waitFor(`(async () =>
    (await window.electronAPI.conversations.load()).activeThreadId === ${JSON.stringify(fixture.thread)})()`);
  await command('Page.reload');
  await waitFor(`(${composer})?.value === ${JSON.stringify(`${fixture.prompt}\n\n${fixture.comment}`)}`);
  for (const name of ['sealed-raster.png', 'sealed-raster-marked.png', 'sealed-raster-resized.png']) {
    await waitFor(`Boolean(${label('button', `Remove ${name}`)})`);
  }
  await click(label('button', 'Send message'));
  await waitFor(`document.body.innerText.includes(${JSON.stringify(fixture.final)})`);
} catch (error) {
  console.error(await evaluate(`Array.from(document.querySelectorAll('button[aria-label], dialog h2'),
    (control) => control.getAttribute('aria-label') ?? control.textContent)`));
  throw error;
} finally {
  socket.close();
}
