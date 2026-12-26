import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

// Execute the actual bridge modules with in-memory inline and staged replies.
const require = createRequire(import.meta.url);
require.extensions['.ts'] = (module, filename) => {
  const { outputText } = ts.transpileModule(readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  module._compile(outputText, filename);
};
globalThis.BroadcastChannel = undefined;
globalThis.EventSource = undefined;
const { invoke, subscribe } = require('../src/ui-bridge/transport.ts');
const { loadConversationSnapshot, loadConversationSelection, saveConversationSnapshot } =
  require('../src/ui-bridge/conversationSnapshots.ts');
const events = [];
for (const name of ['chat-coordination:changed', 'bot-chat:changed', 'chat-notes:changed']) {
  subscribe(name, (payload) => events.push([name, payload]));
}
const window = { owner: 'window', page: 'page' };
const first = { id: 'a', title: 'First', messages: [] };
const second = { id: 'b', title: 'Second', messages: [] };
let snapshot = { revision: 1, threads: [first], drafts: {} };
let staged;
globalThis.fetch = async (path, options) => {
  if (path === '/api/conversation-transfer') {
    return new Response(options.headers['X-Antimatter-Operation'] === 'read' ? staged : null);
  }
  const { channel } = JSON.parse(options.body);
  let result = snapshot;
  if (channel === 'conversation-transfer:read-selection') result = { stored: { revision: 99, threads: [] } };
  else if (channel.startsWith('conversation-transfer:')) {
    staged = new TextEncoder().encode(JSON.stringify(snapshot));
    result = { transfer: 'test', bytes: staged.length };
  }
  return Response.json({ ok: true, result });
};

function expectChanges(threadIds) {
  assert.deepEqual(events.splice(0), [
    ['chat-coordination:changed', { threadIds }],
    ['bot-chat:changed', { channelIds: [], threadIds, settingsChanged: false }],
  ]);
}
await loadConversationSnapshot(window);
await loadConversationSelection(window, ['b']);
for (let i = 0; i < 20; ++i) {
  snapshot = { revision: i + 2, threads: [{ ...first, messages: [{ content: 'x'.repeat(i) }] }], drafts: { a: i } };
  await invoke('conversations:save', snapshot);
}
assert.deepEqual(events, []);
snapshot = { revision: 22, threads: [first, second] };
await invoke('conversations:save', snapshot);
expectChanges(['a', 'b']);
snapshot = { revision: 23, threads: [second, first] };
await saveConversationSnapshot(window, snapshot);
assert.deepEqual(events, []);
snapshot = { revision: 24, threads: [{ ...second, title: 'Renamed' }, first] };
await saveConversationSnapshot(window, snapshot);
expectChanges(['b', 'a']);
snapshot = { revision: 25, threads: [second, { ...first, directory: '/project' }] };
await invoke('conversations:save', snapshot);
expectChanges(['b', 'a']);
snapshot = { revision: 26, threads: [second], notesDeleted: ['a'] };
await saveConversationSnapshot(window, snapshot);
assert.deepEqual(events.shift(), ['chat-notes:changed', { kind: 'deleted', threadId: 'a' }]);
expectChanges(['b']);
snapshot = { revision: 25, threads: [first, second] };
await invoke('conversations:load');
assert.deepEqual(events, []);
snapshot = { revision: 27, threads: [], notesDeleted: ['b'] };
await invoke('conversations:save', snapshot);
assert.deepEqual(events.shift(), ['chat-notes:changed', { kind: 'deleted', threadId: 'b' }]);
expectChanges([]);
console.log('PASS inline and staged catalog changes, selective loads and quiet streaming checkpoints');

const { checkpointConversations } = require('../src/ui-bridge/conversationSnapshots.ts');
const archives = [];
const binding = { path: '/project', confirmed: true, identity: 'root' };
const sent = { revision: 27, activeThreadId: 'a', threads: [
  { ...first, directory: '/project', revision: 4, messages: [{ id: 'reply', role: 'assistant', content: 'delta' }] },
] };
let stored = { revision: 28, threads: [
  { id: 'a', title: 'First', revision: 5, directory: '/project', workspaceBinding: binding },
] };
let state = 'inline';
let closed = 0;
let writes = 0;
let bytes = 0;
let expectedBytes;
let inlineCalls = 0;
globalThis.fetch = async (path, options) => {
  if (path === '/api/conversation-transfer') {
    assert.equal(options.headers['X-Antimatter-Operation'], 'write', 'Receipts must never fetch the full snapshot');
    assert.equal(+options.headers['X-Antimatter-Offset'], bytes);
    writes++;
    bytes += options.body.size;
    return new Response(null);
  }
  const { channel, args } = JSON.parse(options.body);
  let result;
  if (channel === 'conversations:save') {
    inlineCalls++;
    assert.equal(args.length, 2);
    assert.equal(args[1], 'receipt');
    if (state === 'rejected') return Response.json({ ok: false, error: 'Stale owner' }, { status: 403 });
    if (state !== 'inline') {
      return Response.json({ ok: false, error: 'The conversation store exceeds 24 MiB. Preserved.' }, { status: 422 });
    }
    result = stored;
  } else if (channel === 'conversation-transfer:begin-write') {
    assert.deepEqual(args.slice(0, 2), ['window', 'page']);
    expectedBytes = args[3];
    bytes = 0;
    result = { transfer: 'write-lease', bytes: expectedBytes };
  } else if (channel === 'conversation-transfer:commit') {
    assert.deepEqual(args, ['window', 'page', 'write-lease', 'receipt']);
    assert.equal(bytes, expectedBytes);
    if (state === 'revoked') return Response.json({ ok: false, error: 'Revoked' }, { status: 403 });
    result = stored;
  } else {
    assert.equal(channel, 'conversation-transfer:close');
    assert.deepEqual(args, ['window', 'page', 'write-lease']);
    closed++;
    result = null;
  }
  return Response.json({ ok: true, result });
};
const checkpoint = (patch) => checkpointConversations(patch, async () => window, (candidate) => archives.push(candidate));
const receipt = await checkpoint(sent);
assert.deepEqual(receipt, { revision: 28, threads: [
  { id: 'a', revision: 5, directory: '/project', workspaceBinding: binding },
] });
expectChanges(['a']);
assert.equal(archives.length, 1);
assert.equal(archives[0].revision, 28);
assert.equal(archives[0].threads[0].revision, 5);
assert.equal(archives[0].threads[0].messages, sent.threads[0].messages);
assert.equal(sent.threads[0].revision, 4);
const stable = stored;
stored = { revision: 27, threads: [{ ...stored.threads[0], title: 'Stale', workspaceBinding: { ...binding, identity: 'stale' } }] };
await checkpointConversations(sent, async () => window, () => {});
stored = stable;
await checkpointConversations(sent, async () => window, () => {});
assert.deepEqual(events, [], 'Late stale responses must not invalidate the current title or scope');
stored = { revision: 29, threads: [{ ...stored.threads[0], workspaceBinding: { ...binding, identity: 'replaced' } }] };
await checkpointConversations(sent, async () => window, () => {});
expectChanges(['a']);
stored = { ...stable, revision: 30 };
await checkpointConversations(sent, async () => window, () => {});
expectChanges(['a']);
state = 'rejected';
await assert.rejects(checkpoint(sent), /Stale owner/);
assert.equal(writes, 0);
state = 'revoked';
await assert.rejects(checkpoint(sent), /Revoked/);
assert.equal(closed, 1);
assert.equal(archives.length, 1);
state = 'overflow';
assert.deepEqual(await checkpoint(sent), { ...receipt, revision: 30 });
assert.equal(closed, 2);
assert.equal(archives.length, 2);
assert.deepEqual(events, []);
stored = { revision: 31, threads: [], notesDeleted: ['a'] };
const beforeLarge = inlineCalls;
const large = await checkpoint({ ...sent, drafts: { a: { text: 'x'.repeat(24 * 1024 * 1024) } } });
assert.deepEqual(large, { revision: 31, threads: [] });
assert.equal(inlineCalls, beforeLarge);
assert.equal(closed, 3);
assert(writes > 48);
assert.equal(archives.length, 2);
assert.deepEqual(events.shift(), ['chat-notes:changed', { kind: 'deleted', threadId: 'a' }]);
expectChanges([]);
console.log('PASS compact receipts, accepted revisions, archive candidates, staged recovery and lease cleanup');
