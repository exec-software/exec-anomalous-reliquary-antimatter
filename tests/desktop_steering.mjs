import assert from 'node:assert/strict';
import { openRenderer } from './steering_driver.mjs';

const [debug, origin, owner, surface, prompt, note] = process.argv.slice(2);
const { socket, command, evaluate, wait, click } = await openRenderer(debug);
const message = `document.querySelector('textarea[aria-label="Message"]')`;
const button = label => `document.querySelector('button[aria-label="${label}"]:enabled')`;
const edit = `document.querySelector('button[title="Put it back in the composer"]:enabled')`;
const send = `document.querySelector('button[title="Interrupt the model and send this now"]:enabled')`;

async function type(text) {
  await wait(`(${message})?.disabled === false`);
  await evaluate(`(${message}).focus()`);
  await command('Input.insertText', { text });
}

try {
  await command('Page.enable');
  await command('Page.addScriptToEvaluateOnNewDocument', {
    source: `Object.defineProperty(window, '__antimatterWindowAuthority', {value: ${JSON.stringify(owner)}});
      const send = window.fetch.bind(window);
      window.controls = [];
      window.fetch = (url, options) => {
        if (url === '/api/bridge' && typeof options?.body === 'string') {
          const { channel, args } = JSON.parse(options.body);
          if (channel === 'chat:steer-cancel') window.controls.push(['edit', args[2]]);
          if (channel === 'chat:steer' && args[3]) window.controls.push(['send', args[4]]);
          if (channel === 'chat:steer' && args[2] === 'Rejected edit') {
            return Promise.resolve(Response.json({ ok: true, result: false }));
          }
        }
        return send(url, options);
      } `,
  });
  await command('Page.navigate', { url: surface === 'legacy' ? new URL('?surface=legacy', origin).href : origin });
  await type(prompt);
  assert.equal(await evaluate(`Boolean(document.querySelector('button[aria-label="Arrangements (ctrl-shift-K)"]'))`), surface === 'lambda');
  await wait(`Boolean(${button('Send message')})`);
  await click(button('Send message'));
  await wait("document.body.innerText.includes('First response.')");
  await type(note);
  await wait(`Boolean(${button('Queue steer')})`);
  await click(button('Queue steer'));
  await wait(`Boolean(${edit})`);
  await type('Rejected edit');
  await wait(`Boolean(${button('Replace queued steer')})`);
  await click(button('Replace queued steer'));
  await wait(`(${message}).value === 'Rejected edit' && Boolean(${edit})`);
  // Submitting the old text again will not generate a second host receipt.
  await evaluate(`(${message}).select()`);
  await command('Input.insertText', { text: note });
  await wait(`(${message}).value === ${JSON.stringify(note)}`);
  await click(button('Replace queued steer'));
  await wait(`(${message}).value === '' && Boolean(${edit})`);
  await click(edit);
  await wait(`(${message}).value === ${JSON.stringify(note)} && Boolean(${button('Queue steer')})`);
  await click(button('Queue steer'));
  await wait(`Boolean(${send})`);
  await click(send);
  await wait("document.body.innerText.includes('Second response.')");
  await wait(`!document.querySelector('button[aria-label="Stop generating"]')`);
  const controls = await evaluate('window.controls');
  assert.deepEqual(controls.map(([kind]) => kind), ['edit', 'send']);
  for (const [, id] of controls) assert.match(id, /^[a-f0-9]{32}$/);
  assert.notEqual(controls[0][1], controls[1][1]);
} finally {
  socket.close();
}
