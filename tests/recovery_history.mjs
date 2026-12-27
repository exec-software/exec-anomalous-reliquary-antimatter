import assert from 'node:assert/strict';
import { test } from 'node:test';
import { prepareRecoveryHistory, recoveryCheckpoint, recoveryCheckpointText } from '../renderer/src/lib/recoveryHistory.ts';
import { buildGuidanceTranscriptParts } from '../renderer/src/lib/conversationGuidance.ts';
import { mergeHostThread, settleRestoredMessage } from '../renderer/src/lib/conversationSync.ts';
import { sanitizeConversationRequest, visibleRequestMessages } from '../src/api/requestMessages.ts';
import { beginTurn, deliverSteer, dropSteer, queueSteer, reconcileDesktopGuidance } from '../renderer/src/lib/liveTurns.ts';

test('a rejected edit restores the live receipt unless it was delivered during the edit', () => {
  const run = beginTurn({}, 'chat', { runId: 'run', source: null, startedAt: 10 });
  const apply = (state, status) => reconcileDesktopGuidance(state, 'chat', 'run',
    [{ id: 'one', status, text: 'First', at: 12, contentOffset: 3 }]);
  const reject = (state) => dropSteer(state, 'run', state.chat.steer);
  const pending = queueSteer(run, 'run', 'First');
  const accepted = apply(pending, 'queued');
  const edit = queueSteer(accepted, 'run', 'Replacement');
  assert.deepEqual(reject(edit).chat.steer, accepted.chat.steer);
  assert.deepEqual(reject(apply(queueSteer(pending, 'run', 'Replacement'), 'queued')).chat.steer, accepted.chat.steer);
  assert.equal(reject(apply(edit, 'delivered')).chat.steer, null);
  assert.equal(reject(apply(edit, 'cancelled')).chat.steer, null);
  const spoken = queueSteer(run, 'run', 'Spoken', undefined, 'voice');
  const replacement = queueSteer(spoken, 'run', 'Replacement');
  assert.deepEqual(reject(replacement).chat.steer, spoken.chat.steer);
  assert.equal(reject(deliverSteer(replacement, 'run', 'Spoken', undefined, 'voice')).chat.steer, null);
});

test('old guidance events and timers cannot clear the next copy of a note', () => {
  const run = beginTurn({}, 'chat', { runId: 'run', source: null, startedAt: 10 });
  const note = 'Use the next example.';
  const receipt = (id, status) => ({ id, status, text: note, at: 12, contentOffset: 3 });
  const apply = (state, ...changes) => reconcileDesktopGuidance(state, 'chat', 'run', changes);
  const first = apply(queueSteer(run, 'run', note), receipt('one', 'queued'), receipt('one', 'delivered'));
  assert.equal(first.chat.steer.delivered, true);
  const next = apply(queueSteer(first, 'run', note), receipt('two', 'queued'));
  assert.equal(next.chat.steer.guidanceId, 'two');
  assert.equal(apply(next, receipt('one', 'cancelled'), receipt('one', 'delivered')), next);
  assert.equal(reconcileDesktopGuidance(next, 'chat', 'other', [receipt('two', 'cancelled')]), next);
  const delivered = apply(next, receipt('two', 'delivered'));
  assert.equal(dropSteer(delivered, 'run', first.chat.steer), delivered);
  assert.equal(dropSteer(delivered, 'run', delivered.chat.steer).chat.steer, null);
  assert.equal(apply(next, receipt('two', 'cancelled')).chat.steer, null);
  assert.equal(apply(next, receipt('two', 'undelivered')).chat.steer.note, note);
});

test('Particle interruptions preserve partial text and omit empty assistant rows from later model requests', () => {
  const visible = [
    { id: 'question', role: 'user', content: 'Please continue' },
    { id: 'empty', role: 'assistant', content: '', meta: { interrupted: true, sourceName: 'Particle' } },
    { id: 'partial', role: 'assistant', content: 'So far', meta: { interrupted: true, sourceName: 'Particle' } },
  ];
  const projected = visibleRequestMessages(visible);
  assert.deepEqual(projected.map(({ id }) => id), ['question', 'partial']);
  const cached = visible.map(({ meta, ...message }) => message);
  assert.deepEqual(sanitizeConversationRequest(cached, visible), [cached[0], cached[2]]);
  assert.equal(visible[1].meta.interrupted, true);
});

test('recover through an inclusive checkpoint with fresh identities and visible prose', () => {
  const messages = [
    { id: 'system', role: 'system', content: 'Original private instructions' },
    { id: 'prompt', role: 'user', content: 'Keep this request.', attachments: [{ id: 'private-attachment' }] },
    {
      id: 'answer', role: 'assistant',
      content: '<think>Private reasoning</think>Useful update.<tool_calls>private arguments</tool_calls>',
      meta: {
        createdAt: 100, finishedAt: 200, chunks: 2, reasoningTokens: 20,
        tools: [{ status: 'done', args: 'private arguments', result: 'private output' }],
        voiceGuidance: [{ text: 'Private voice note' }],
      },
    },
    { id: 'later', role: 'user', content: 'Exclude this later prompt.' },
  ];
  const original = structuredClone(messages);
  const recovered = prepareRecoveryHistory(messages, 'answer');
  assert.deepEqual(recovered.map(({ id, ...message }) => message), [
    { role: 'user', content: 'Keep this request.', meta: { createdAt: 0 } },
    { role: 'assistant', content: 'Useful update.', meta: { createdAt: 100 } },
  ]);
  assert.equal(new Set(recovered.map(({ id }) => id)).size, 2);
  assert.ok(recovered.every(({ id }) => !messages.some((source) => source.id === id)));
  assert.deepEqual(messages, original);
  assert.deepEqual(prepareRecoveryHistory(messages, 'missing'), []);
});

test('omit failed or in-flight replies and tool or agent-only history', () => {
  const messages = [
    { id: 'prompt', role: 'user', content: 'Discuss the literal <think> tag.' },
    { id: 'legacy', role: 'assistant', content: 'An imported reply.\n[TOOL_CALLS]{}' },
    { id: 'interrupted', role: 'assistant', content: 'Interrupted text.', meta: { chunks: 1 } },
    { id: 'failed', role: 'assistant', content: 'Failed reply.', meta: { failed: true } },
    { id: 'operational', role: 'assistant', content: 'Connection error.', meta: { operationalError: {} } },
    { id: 'pending', role: 'assistant', content: 'Waiting on approval.', meta: { tools: [{ awaitingApproval: true }] } },
    { id: 'running', role: 'assistant', content: 'Running.', meta: { tools: [{ status: 'running' }] } },
    { id: 'raw', role: 'assistant', content: '<tool_result>Unfinished payload' },
    { id: 'tool', role: 'tool', content: 'Unstructured internal results' },
  ];
  const visible = ['Discuss the literal <think> tag.', 'An imported reply.'];
  assert.deepEqual(messages.map(recoveryCheckpointText).filter(Boolean), visible);
  assert.deepEqual(prepareRecoveryHistory(messages).map(({ content }) => content), visible);
  assert.deepEqual(prepareRecoveryHistory(messages.slice(1)), []);
});

test('bound the copied tail without breaking Unicode or losing the newest instruction', () => {
  const messages = Array.from({ length: 24 }, (_, index) => ({
    id: `message-${index}`,
    role: index % 2 === 0 ? 'assistant' : 'user',
    content: `Start ${index} ${'😀'.repeat(4_000)} End ${index}`,
  }));
  const recovered = prepareRecoveryHistory(messages);
  assert.equal(recovered[0].role, 'user');
  assert.ok(recovered.length <= 16);
  assert.ok(recovered.reduce((sum, { content }) => sum + content.length, 0) <= 16_000);
  assert.ok(recovered.every(({ content }) => content.length <= 4_000 && new TextDecoder().decode(new TextEncoder().encode(content)) === content));
  assert.match(recovered.at(-1).content, /^Start 23 .* End 23$/s);
  assert.equal(prepareRecoveryHistory(messages.map((message) => ({ ...message, role: 'user', content: 'short' }))).length, 16);
});

test('steering and spoken guidance retain their place among text and tools when the host confirms delivery', () => {
  const note = { id: 'typed', text: 'My correction', at: 12, contentOffset: 3, status: 'queued' };
  const delivered = { ...note, status: 'delivered' };
  const voice = { id: 'spoken', text: 'First instruction', at: 11, contentOffset: 3, status: 'delivered' };
  const local = { messages: [{ id: 'live', role: 'assistant', content: 'A😀B', meta: {
    createdAt: 10, voiceGuidance: [voice], typedGuidance: [note],
  } }] };
  const host = { messages: [{ id: 'live', role: 'assistant', content: 'A', meta: {
    createdAt: 10, typedGuidance: [delivered],
  } }] };
  const [message] = mergeHostThread(local, host, 'live').messages;
  assert.equal(message.content, 'A😀B');
  assert.deepEqual(message.meta.typedGuidance, [delivered]);
  const parts = buildGuidanceTranscriptParts(message.content, [{ contentOffset: 3, callId: 'tool' }],
    message.meta.voiceGuidance, message.meta.typedGuidance);
  assert.deepEqual(parts.map(part => part.kind === 'text' ? part.text : part.kind), ['A😀', 'tools', 'voice', 'typed', 'B']);
  const recovered = prepareRecoveryHistory([{ id: 'ask', role: 'user', content: 'Start' }, message]);
  assert.deepEqual(recovered.map(({ role, content }) => [role, content]), [
    ['user', 'Start'], ['assistant', 'A😀'], ['user', voice.text], ['user', note.text], ['assistant', 'B'],
  ]);
});

test('recovery retains corrections from failed turns and omits every unconfirmed note', () => {
  const typedGuidance = ['replaced', 'cancelled', 'queued', 'undelivered', 'delivered'].map((status, index) => ({
    id: status, status, text: 'Note ' + status, at: index, contentOffset: 200,
  }));
  const broken = { id: 'broken', role: 'assistant', content: 'Private partial reply', meta: { failed: true, typedGuidance } };
  const checkpoint = recoveryCheckpoint(broken);
  assert.deepEqual(checkpoint, { id: 'broken', role: 'user', text: 'Note delivered' });
  assert.equal(recoveryCheckpoint({ ...broken, meta: { failed: true, typedGuidance: typedGuidance.slice(0, -1) } }), null);
  const recovered = prepareRecoveryHistory([{ id: 'ask', role: 'user', content: 'Start' }, broken], checkpoint.id);
  assert.deepEqual(recovered.map(({ role, content }) => [role, content]), [['user', 'Start'], ['user', 'Note delivered']]);
});

test('restoring a chat leaves missing fields absent and settles only recorded activity', () => {
  const legacy = { id: 'old', role: 'assistant', content: 'Answer', meta: {
    createdAt: 1, finishedAt: 2, tools: [], voiceGuidance: [],
  } };
  assert.equal(settleRestoredMessage(legacy), legacy);
  assert.equal(Object.hasOwn(legacy.meta, 'typedGuidance'), false);
  const empty = { ...legacy, meta: { createdAt: 1, typedGuidance: [] } };
  assert.equal(settleRestoredMessage(empty), empty);

  const note = { id: 'steer', text: 'Wait', at: 2, contentOffset: 0, status: 'queued' };
  const queued = { ...legacy, meta: { createdAt: 1, typedGuidance: [note] } };
  const settled = settleRestoredMessage(queued);
  assert.deepEqual(settled.meta, { createdAt: 1, typedGuidance: [{ ...note, status: 'undelivered' }] });
  assert.equal(note.status, 'queued');
  const spoken = settleRestoredMessage({ ...legacy, meta: { createdAt: 1, voiceGuidance: [note] } });
  assert.deepEqual(spoken.meta, { createdAt: 1, voiceGuidance: [{ ...note, status: 'undelivered' }] });
});
