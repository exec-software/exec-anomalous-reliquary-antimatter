import type { ContextReport, DebugState, PreviewItem, StoredConversations, ToolActivity } from '../../renderer/src/types';
import { NATIVE_PROJECT_IPC, type NativeBuildProgress } from '../api/nativeProject';
import type { DesktopPreferences } from '../api/desktopPreferences';
import { CHAT_NOTES_IPC, type ChatNoteChange } from '../api/chatNotes';
import type { BotChatChange } from '../api/botChat';
import type { ChatCoordinationState } from '../api/chatCoordination';
import type { NotificationSettings } from '../api/notifications';
import type { InferenceMetricsEvent } from '../../renderer/src/lib/inferenceMetrics';

type BridgeResponse = { ok: true; result?: unknown } | { ok: false; error?: unknown };
type BridgeEvent = { channel: string; payload: unknown };
type Listener = (payload: unknown) => void;

const listeners = new Map<string, Set<Listener>>();
const localChannels = new Set([
  'image-editor:changed', 'movie:changed', 'audio-editor:changed', 'model-studio:changed',
  'appearance:changed', 'desktop:changed', 'setup:changed', 'memory:changed', 'sidebar:changed',
  'providers:changed', 'conversations:changed', 'features:changed', 'code-review:changed', CHAT_NOTES_IPC.changed,
  'notifications:changed', 'model-workloads:changed', 'agents:changed',
  'pensieve-library:changed', 'bot-chat:changed', 'chat-coordination:changed',
]);
let receivingEvents = false;
let eventStreamOpen = false;
let localBroadcast: BroadcastChannel | null | undefined;
let managedModelsRevision = 0;
let managedModelsTimer: number | undefined;
let readingManagedModels = false;
let botChatInboxRevision = 0;
let botChatInboxTimer: number | undefined;
let readingBotChatInbox = false;

export class BridgeError extends Error {
  constructor(readonly channel: string, readonly status: number, message: string) {
    super(message);
    this.name = 'BridgeError';
  }
}

export async function requestBridge(channel: string, args: unknown[], accept: string, signal?: AbortSignal, keepalive = false): Promise<Response> {
  try {
    const body = JSON.stringify({ channel, args });
    const chatPayload = channel === 'chat:stream' || channel === 'chat:stream-avatar' || channel === 'conversations:save';
    // Count encoded bytes. Leave room for the ordinary HTTP headers.
    const path = chatPayload && new Blob([body]).size >= 1000 * 1024 ? '/api/chat-payload' : '/api/bridge';
    return await fetch(path, {
      method: 'POST',
      mode: 'same-origin',
      signal,
      keepalive,
      headers: { 'Content-Type': 'application/json', Accept: accept },
      body,
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    throw new BridgeError(channel, 0, `Could not reach Antimatter for ${channel}. ${message}`);
  }
}

export async function invoke<T = unknown>(channel: string, ...args: unknown[]): Promise<T> {
  const response = await requestBridge(channel, args, 'application/json');

  const data = await response.json().catch(() => null) as BridgeResponse | null;
  if (!response.ok || data?.ok !== true) {
    const detail = data?.ok === false && typeof data.error === 'string' ? data.error.trim() : '';
    throw new BridgeError(channel, response.status,
      detail || `Antimatter could not complete ${channel} (HTTP ${response.status}).`);
  }
  publishPersistedChange(channel, data.result, args);
  return data.result as T;
}

export function blobDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => {
      if (typeof reader.result === 'string') resolve(reader.result);
      else reject(new Error('Could not read the preview data.'));
    }, { once: true });
    reader.addEventListener('error', () => reject(reader.error), { once: true });
    reader.readAsDataURL(blob);
  });
}

export function send(channel: string, ...args: unknown[]): void {
  // Reporting a renderer error must not trigger a second renderer error if the host is gone.
  void invoke(channel, ...args).catch((error) => console.warn(error));
}

function broadcast(): BroadcastChannel | null {
  if (localBroadcast !== undefined) return localBroadcast;
  localBroadcast = null;
  if (typeof BroadcastChannel === 'undefined') return localBroadcast;
  try {
    localBroadcast = new BroadcastChannel('antimatter:persisted-state');
    localBroadcast.onmessage = ({ data }: MessageEvent<Partial<BridgeEvent> | null>) => {
      if (typeof data?.channel === 'string' && localChannels.has(data.channel) &&
          (!eventStreamOpen || data.channel === 'movie:changed' || data.channel === 'audio-editor:changed' || data.channel === 'model-studio:changed' ||
            data.channel === 'image-editor:changed' || data.channel === 'sidebar:changed' || data.channel === 'agents:changed' || data.channel === 'pensieve-library:changed' ||
            data.channel === 'bot-chat:changed' || data.channel === 'chat-coordination:changed')) {
        deliver(data.channel, data.payload);
      }
    };
  } catch { /* WebViews without shared storage still receive updates in the editing window. */ }
  return localBroadcast;
}

function deliver(channel: string, payload: unknown): void {
  for (const handle of [...(listeners.get(channel) ?? [])]) {
    try { handle(payload); }
    catch (error) { queueMicrotask(() => { throw error; }); }
  }
}

export function emitChatEvent(kind: 'content' | 'reasoning', id: string, content: string): void {
  deliver(kind === 'content' ? 'chat:stream-data' : 'chat:reasoning', { id, content });
}

export function emitChatNotice(id: string, threadId: string, notice: import('../api/toasts').ToastInput): void {
  deliver('chat:notice', { ...notice, id, threadId });
}

export function emitChatWaiting(id: string, waiting: boolean): void {
  deliver('chat:waiting', { id, waiting, at: Date.now() });
}

export function emitChatGuidance(threadId: string, runId: string, responseMessageId: string,
  guidance: import('../api/typedGuidance').TypedGuidance[]): void {
  deliver('chat:guidance', { threadId, runId, responseMessageId, guidance });
}

export function emitChatSteered(id: string, note: string): void {
  deliver('chat:steered', { id, note, at: Date.now() });
}

export function emitInferenceMetrics(event: InferenceMetricsEvent): void {
  deliver('chat:metrics', event);
}

export function emitChatContext(report: ContextReport): void {
  deliver('chat:context', report);
}

export function emitToolActivity(activity: ToolActivity): void {
  deliver(activity.awaitingApproval ? 'tools:approval-request' : 'tools:activity', activity);
}

export function emitPreview(item: PreviewItem): void {
  deliver('preview:show', item);
}

export function emitQuestionWaiting(question: import('../../renderer/src/types').QuestionWaiting): void {
  deliver('ask:waiting', question);
}

export function emitQuestionSettled(question: import('../../renderer/src/types').QuestionSettled): void {
  deliver('ask:settled', question);
}

export function emitGeneratedImage(documentId: string): void {
  const channel = 'image-editor:changed';
  const payload = { documentId };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitUpdateRestartRequested(request: { requestId: string; version: string }): void {
  deliver('updates:prepare-restart', request);
}

export function emitUpdateRestartReleased(requestId: string): void {
  deliver('updates:restart-released', { requestId });
}

export function emitAgentsChanged(): void {
  const channel = 'agents:changed';
  const payload = { at: Date.now() };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitBotChatChanged(payload: BotChatChange): void {
  const channel = 'bot-chat:changed';
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitChatCoordinationChanged(payload: { threadIds: string[] }): void {
  const channel = 'chat-coordination:changed';
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitMemoryChanged(): void {
  const channel = 'memory:changed';
  const payload = { at: Date.now() };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitToolGrantsChanged(): void {
  deliver('tool-grants:changed', undefined);
}

export function emitMovieChanged(productionId: string | null): void {
  const channel = 'movie:changed';
  const payload = { productionId };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitModelStudioChanged(documentId: string | null): void {
  const channel = 'model-studio:changed';
  const payload = { documentId };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitAudioChanged(documentId: string): void {
  const channel = 'audio-editor:changed';
  const payload = { documentId };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitImageChanged(documentId: string): void {
  const channel = 'image-editor:changed';
  const payload = { documentId };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitEnvironmentRunOutput(id: string, data: string): void {
  deliver('env:output', { id, data, source: 'run' });
}

export function emitEnvironmentRunExit(id: string, exit: { code: number; signal?: number }): void {
  deliver('env:exit', { id, ...exit, source: 'run' });
}

export function emitNativeProjectProgress(progress: NativeBuildProgress): void {
  deliver(NATIVE_PROJECT_IPC.progress, progress);
}

export function emitCodeReviewChanged(payload: { workspace: string; reviewId: string }): void {
  const channel = 'code-review:changed';
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitChatNoteChange(payload: ChatNoteChange): void {
  const channel = CHAT_NOTES_IPC.changed;
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function emitDesktopPreferences(settings: DesktopPreferences): void {
  if (eventStreamOpen) return;
  const channel = 'desktop:changed';
  deliver(channel, settings);
  broadcast()?.postMessage({ channel, payload: settings });
}

export function emitNotificationSettings(settings: NotificationSettings): void {
  const channel = 'notifications:changed';
  deliver(channel, settings);
  broadcast()?.postMessage({ channel, payload: settings });
}

export function emitTerminalData(id: string, data: string, offset: number): void {
  deliver('terminal:data', { id, data, offset });
}

export function emitTerminalExit(id: string, exit: { code: number; signal?: number }): void {
  deliver('terminal:exit', { id, ...exit });
}

export function emitTerminalCommand(session: import('../main/terminal').SessionInfo): void {
  deliver('terminal:command', session);
}

export function emitDebugState(state: DebugState): void {
  deliver('env:debug-state', state);
}

export function emitDebugOutput(id: string, data: string): void {
  deliver('env:output', { id, data, source: 'debug' });
}

export function emitDebugExit(id: string, exit: { code: number; signal?: number }): void {
  deliver('env:exit', { id, ...exit, source: 'debug' });
}

export async function publishWorkspaceChange(threadId: string): Promise<void> {
  const stored = await invoke<StoredConversations>('conversations:load');
  const thread = stored.threads.find((item) => item.id === threadId);
  if (!thread) return;
  const channel = 'conversations:changed';
  const payload = { change: { kind: 'workspace', revision: stored.revision ?? 0, threadId }, stored };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export function publishImportedSidebar(revision?: number): void {
  const channel = 'sidebar:changed';
  const payload = { revision };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

export async function publishChatImport(importedThreadIds: string[]): Promise<void> {
  const stored = await invoke<StoredConversations>('conversations:load');
  const channel = 'conversations:changed';
  const payload = { change: { kind: 'import', revision: stored.revision ?? 0, importedThreadIds }, stored };
  deliver(channel, payload);
  broadcast()?.postMessage({ channel, payload });
}

// Keep only collaboration metadata. Message and draft checkpoints must not
// invalidate every peer and channel, or keep a second transcript in memory.
let conversationCatalog: { revision: number; rows: Map<string, string> } | undefined;

type CatalogSnapshot = {
  revision?: number;
  threads: Array<Pick<StoredConversations['threads'][number], 'id' | 'title' | 'directory' | 'workspaceBinding'>>;
  notesDeleted?: string[];
};

export function observeConversationSnapshot(snapshot: CatalogSnapshot, saved: boolean): void {
  if (saved && Array.isArray(snapshot.notesDeleted)) {
    for (const threadId of snapshot.notesDeleted) {
      if (typeof threadId === 'string') emitChatNoteChange({ kind: 'deleted', threadId });
    }
  }
  const revision = snapshot.revision ?? 0;
  const previous = conversationCatalog;
  if (previous && revision < previous.revision) return;
  const rows = new Map<string, string>();
  let changed = previous ? previous.rows.size !== snapshot.threads.length
    : saved && (snapshot.threads.length > 0 || !!snapshot.notesDeleted?.length);
  for (const { id, title, directory, workspaceBinding: scope } of snapshot.threads) {
    const key = JSON.stringify([title, directory, scope?.path, scope?.confirmed, scope?.identity, scope?.grantId]);
    rows.set(id, key);
    if (previous && previous.rows.get(id) !== key) changed = true;
  }
  conversationCatalog = { revision, rows };
  if (changed) {
    const threadIds = [...rows.keys()];
    emitChatCoordinationChanged({ threadIds });
    emitBotChatChanged({ channelIds: [], threadIds, settingsChanged: false });
  }
}

function publishPersistedChange(operation: string, result: unknown, args: unknown[]): void {
  const publish = (channel: string, payload: unknown) => {
    deliver(channel, payload);
    broadcast()?.postMessage({ channel, payload });
  };
  if (operation === 'movie:create' || operation === 'movie:edit' || operation === 'movie:remove' || operation === 'movie:adopt-one-off') {
    const productionId = operation !== 'movie:remove' && result && typeof result === 'object' && 'id' in result && typeof result.id === 'string'
      ? result.id : null;
    emitMovieChanged(productionId);
    return;
  }
  if (['agents:save', 'agents:remove', 'agents:dispatch', 'agents:cancelTask', 'agents:removeTask',
    'agents:setSchedulePaused', 'agents:reschedule'].includes(operation)) {
    emitAgentsChanged();
    return;
  }
  if (operation === 'pensieve-library:update' && result && typeof result === 'object' && 'revision' in result) {
    publish('pensieve-library:changed', { revision: result.revision });
    return;
  }
  if (operation === 'hag:enable' || operation === 'hag:disable' || operation === 'hag:dismissWelcome') {
    publish('hag:changed', result);
    return;
  }
  if (operation === 'bot-chat:configure' || operation === 'bot-chat:create-channel' ||
      operation === 'bot-chat:update-channel' || operation === 'bot-chat:post-human' || operation === 'bot-chat:moderate') {
    const settingsChanged = operation === 'bot-chat:configure';
    const channelIds = typeof args[1] === 'string' ? [args[1]] : [];
    publish('bot-chat:changed', { channelIds, threadIds: [], settingsChanged });
    return;
  }
  if ((operation === 'chat-coordination:connect' || operation === 'chat-coordination:disconnect') &&
    typeof args[1] === 'string' && typeof args[2] === 'string') {
    publish('chat-coordination:changed', { threadIds: [args[1], args[2]] });
    return;
  }
  if (operation === 'chat-coordination:dismiss' && typeof args[1] === 'string') {
    const message = (result as ChatCoordinationState | undefined)?.messages.find(({ id }) => id === args[2]);
    publish('chat-coordination:changed', { threadIds: message ? [message.sourceThreadId, message.targetThreadId] : [args[1]] });
    return;
  }
  if (operation === 'providers:import-v55-profiles-commit') {
    const selection = args[2] as { selected: string[] };
    for (const slot of selection.selected) {
      const separator = slot.indexOf('::');
      publish('model-workloads:changed', {
        providerId: slot.slice(0, separator), modelId: slot.slice(separator + 2), selectionChanged: false,
      });
    }
    return;
  }
  if (eventStreamOpen) return;
  const selectionChanged = operation === 'model:set' || operation === 'model-workloads:activate'
    || operation === 'model-workloads:confirm-engine-activation'
    || (operation === 'model-workloads:preview-engine-activation' && !!result && typeof result === 'object' && 'choice' in result);
  if (selectionChanged || operation === 'model-workloads:create' || operation === 'model-workloads:update'
      || operation === 'model-workloads:remove' || operation === 'model-workloads:setDefault'
      || operation === 'model-workloads:setDefaultSettings' || operation === 'model-workloads:setThinking') {
    publish('model-workloads:changed', { providerId: args[0], modelId: args[1], selectionChanged });
  }
  if (['image-editor:create', 'image-editor:commit', 'image-editor:undo',
    'image-editor:redo', 'image-editor:remove'].includes(operation)) {
    publish('image-editor:changed', { documentId: args[0] });
  }
  if (operation === 'appearance:update') publish('appearance:changed', result);
  if (operation === 'features:update' || operation === 'features:configure-api') publish('features:changed', {});
  if (operation === 'desktop:update' || operation === 'desktop:import-v55') publish('desktop:changed', result);
  if (operation === 'notifications:update' || operation === 'notifications:clearSound') publish('notifications:changed', result);
  if (operation === 'setup:assistant' || operation === 'setup:complete') publish('setup:changed', result);
  if (operation === 'setup:assistant' || operation === 'user:set' ||
      operation === 'memory:settings' || operation === 'memory:save' || operation === 'memory:remove') {
    publish('memory:changed', { at: Date.now() });
  }
  if ((operation === 'conversations:load' || operation === 'conversations:save') &&
      result && typeof result === 'object' && 'threads' in result && Array.isArray(result.threads)) {
    observeConversationSnapshot(result as CatalogSnapshot, operation === 'conversations:save');
  }
  if (operation === 'providers:add' || operation === 'providers:delete' || operation === 'providers:credential-replace' ||
      operation === 'providers:model-declare' || operation === 'providers:model-update' || operation === 'providers:model-remove' ||
      (operation === 'providers:refresh' && result && typeof result === 'object' && 'ok' in result && result.ok === true)) {
    publish('providers:changed', { at: Date.now() });
  }
  if (operation === 'sidebar:update' && result && typeof result === 'object' && 'revision' in result
    && typeof result.revision === 'number' && Number.isSafeInteger(result.revision)) {
    // The initiating sidebar applies the returned snapshot. Other windows load
    // their own copy when they receive the same revision notice v1 sent.
    broadcast()?.postMessage({ channel: 'sidebar:changed', payload: { revision: result.revision } });
  }
}

function receiveEvents(): void {
  broadcast();
  if (receivingEvents || typeof EventSource === 'undefined') return;
  receivingEvents = true;
  const source = new EventSource('/api/events');
  let opened = false;
  source.onopen = () => { opened = true; eventStreamOpen = true; };
  source.onerror = () => {
    eventStreamOpen = false;
    // An initial response without an event stream is terminal. Once a stream opened,
    // leave reconnection and Last-Event-ID handling to EventSource.
    if (!opened) source.close();
  };
  source.onmessage = (event) => {
    let item: Partial<BridgeEvent> | null;
    try { item = JSON.parse(event.data) as Partial<BridgeEvent> | null; }
    catch { return; }
    if (typeof item?.channel === 'string') deliver(item.channel, item.payload);
  };
}

export function emitAchievementChange(view: import('../api/achievements').AchievementsView,
  unlocked: import('../api/achievements').AchievementTile[]): void {
  if (!unlocked.length) return;
  for (const tile of unlocked) deliver('achievements:unlocked', tile);
  deliver('achievements:changed', view);
}

export function subscribe<T>(channel: string, callback: (payload: T) => void): () => void {
  const handle: Listener = (payload) => callback(payload as T);
  const handlers = listeners.get(channel) ?? new Set<Listener>();
  handlers.add(handle);
  listeners.set(channel, handlers);
  receiveEvents();
  return () => {
    handlers.delete(handle);
    if (!handlers.size) listeners.delete(channel);
  };
}

const botChatChangeChannel = 'bot-chat:changed';
async function refreshBotChatInbox(owner: () => string | undefined): Promise<void> {
  botChatInboxTimer = undefined;
  readingBotChatInbox = true;
  try {
    const authority = owner();
    if (authority && !document.hidden) {
      const revision = await invoke<number>('bot-chat:inbox-revision', authority);
      if (Number.isSafeInteger(revision) && revision !== botChatInboxRevision) {
        botChatInboxRevision = revision;
        deliver(botChatChangeChannel, { channelIds: [], threadIds: [], settingsChanged: true });
      }
    }
  } catch {
    // Continue observing when the desktop session is ready again.
  } finally {
    readingBotChatInbox = false;
    if (listeners.has(botChatChangeChannel)) {
      botChatInboxTimer = window.setTimeout(() => void refreshBotChatInbox(owner), 2500);
    }
  }
}

export function subscribeBotChatChanges(callback: (change: BotChatChange) => void, owner: () => string | undefined): () => void {
  const unsubscribe = subscribe(botChatChangeChannel, callback);
  if (!readingBotChatInbox && botChatInboxTimer === undefined) void refreshBotChatInbox(owner);
  return () => {
    unsubscribe();
    if (!listeners.has(botChatChangeChannel) && botChatInboxTimer !== undefined) {
      window.clearTimeout(botChatInboxTimer);
      botChatInboxTimer = undefined;
    }
  };
}

async function refreshManagedModels(): Promise<void> {
  managedModelsTimer = undefined;
  readingManagedModels = true;
  try {
    const revision = await invoke<number>('providers:managed-models-revision');
    if (Number.isSafeInteger(revision) && revision !== managedModelsRevision) {
      managedModelsRevision = revision;
      deliver('providers:changed', { at: Date.now() });
    }
  } catch {
    // Keep the next check scheduled if the server is temporarily unavailable.
  } finally {
    readingManagedModels = false;
    if (listeners.has('providers:changed')) {
      managedModelsTimer = window.setTimeout(refreshManagedModels, document.hidden ? 5000 : 1500);
    }
  }
}

export function subscribeProviderChanges(callback: (change: { at: number }) => void): () => void {
  const unsubscribe = subscribe('providers:changed', callback);
  if (!readingManagedModels && managedModelsTimer === undefined) void refreshManagedModels();
  return () => {
    unsubscribe();
    if (!listeners.has('providers:changed') && managedModelsTimer !== undefined) {
      window.clearTimeout(managedModelsTimer);
      managedModelsTimer = undefined;
    }
  };
}
