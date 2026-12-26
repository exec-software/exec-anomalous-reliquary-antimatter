import type { StoredConversations } from '../../renderer/src/types';
import type { ConversationCheckpointReceipt } from '../api/types';
import { BridgeError, invoke, observeConversationSnapshot } from './transport';

interface SnapshotWindow {
  owner: string;
  page: string;
}

interface SnapshotTransfer {
  transfer: string;
  bytes: number;
}

type SaveResult = StoredConversations & { notesDeleted?: string[] };
type ReceiptResult = {
  revision: number;
  threads: Array<ConversationCheckpointReceipt['threads'][number] & { title: string }>;
  notesDeleted?: string[];
};

const inlineLimit = 24 * 1024 * 1024;
const uploadLimit = 32 * 1024 * 1024;
const chunkBytes = 512 * 1024;
let stagedSaves: Promise<unknown> = Promise.resolve();

function control<T>(operation: string, window: SnapshotWindow, ...args: unknown[]): Promise<T> {
  return invoke<T>(`conversation-transfer:${operation}`, window.owner, window.page, ...args);
}

async function transferChunk(window: SnapshotWindow, ticket: string, offset: number, content?: Blob): Promise<Response> {
  let response: Response;
  try {
    response = await fetch('/api/conversation-transfer', {
      method: 'POST',
      mode: 'same-origin',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Antimatter-Window': window.owner,
        'X-Antimatter-Page': window.page,
        'X-Antimatter-Transfer': ticket,
        'X-Antimatter-Operation': content ? 'write' : 'read',
        'X-Antimatter-Offset': String(offset),
      },
      body: content,
    });
  } catch {
    throw new BridgeError('conversation-transfer', 0, 'Could not reach Antimatter for the conversation transfer.');
  }
  if (!response.ok) {
    const failure = await response.json().catch(() => null);
    const message = typeof failure?.error === 'string' ? failure.error : 'Could not transfer the conversation snapshot.';
    throw new BridgeError('conversation-transfer', response.status, message);
  }
  return response;
}

async function readSnapshot(window: SnapshotWindow, ticket: SnapshotTransfer): Promise<SaveResult> {
  if (!Number.isSafeInteger(ticket.bytes) || ticket.bytes < 2 || ticket.bytes > uploadLimit) {
    throw new Error('The conversation transfer has an invalid byte count.');
  }
  const document = new Uint8Array(ticket.bytes);
  for (let offset = 0; offset < document.length; offset += chunkBytes) {
    const response = await transferChunk(window, ticket.transfer, offset);
    const chunk = new Uint8Array(await response.arrayBuffer());
    if (chunk.length !== Math.min(chunkBytes, document.length - offset)) {
      throw new Error('The conversation transfer returned an incomplete byte range.');
    }
    document.set(chunk, offset);
  }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(document)) as SaveResult;
}

async function readAndCloseSnapshot(window: SnapshotWindow, ticket: SnapshotTransfer): Promise<StoredConversations> {
  try {
    return await readSnapshot(window, ticket);
  } finally {
    await control('close', window, ticket.transfer).catch(() => {});
  }
}

export async function loadConversationSnapshot(window?: SnapshotWindow): Promise<StoredConversations> {
  if (!window) return invoke('conversations:load');
  const ticket = await control<SnapshotTransfer | null>('begin-read', window, true);
  if (!ticket) return invoke('conversations:load');
  const snapshot = await readAndCloseSnapshot(window, ticket);
  observeConversationSnapshot(snapshot, false);
  return snapshot;
}

export async function loadConversationSelection(window: SnapshotWindow, threadIds: string[]): Promise<StoredConversations> {
  const reply = await control<SnapshotTransfer | { stored: StoredConversations }>('read-selection', window, threadIds);
  return 'stored' in reply ? reply.stored : readAndCloseSnapshot(window, reply);
}

export function needsConversationTransfer(patch: unknown): boolean {
  return new Blob([JSON.stringify(patch)]).size > inlineLimit;
}

async function stageWrite<T>(window: SnapshotWindow, patch: Partial<StoredConversations>,
  commit: (transfer: string) => Promise<T>): Promise<T> {
  const input = new Blob([JSON.stringify(patch)]);
  const ticket = await control<SnapshotTransfer>('begin-write', window, patch.revision, input.size);
  try {
    for (let offset = 0; offset < input.size; offset += chunkBytes) {
      await transferChunk(window, ticket.transfer, offset, input.slice(offset, offset + chunkBytes));
    }
    return await commit(ticket.transfer);
  } finally {
    await control('close', window, ticket.transfer).catch(() => {});
  }
}

function queueWrite<T>(write: () => Promise<T>): Promise<T> {
  // A large checkpoint may still be transferring when the next edit lands.
  // Serialize these writes through the existing revision-aware merge.
  const pending = stagedSaves.catch(() => {}).then(write);
  stagedSaves = pending;
  return pending;
}

export function saveConversationSnapshot(window: SnapshotWindow, patch: StoredConversations): Promise<SaveResult> {
  return queueWrite(() => stageWrite(window, patch, async (ticket) => {
    const committed = await control<SnapshotTransfer>('commit', window, ticket);
    const result = await readSnapshot(window, committed);
    observeConversationSnapshot(result, true);
    return result;
  }));
}

async function getReceipt(patch: Partial<StoredConversations>, getWindow: () => Promise<SnapshotWindow | undefined>): Promise<ReceiptResult> {
  let inlineError: BridgeError | undefined;
  if (!needsConversationTransfer(patch)) {
    try {
      return await invoke<ReceiptResult>('conversations:save', patch, 'receipt');
    } catch (error) {
      // Host-private data can push a smaller renderer document over the limit.
      if (!(error instanceof BridgeError) || error.status !== 422 ||
          !error.message.startsWith('The conversation store exceeds 24 MiB.')) throw error;
      inlineError = error;
    }
  }
  const window = await getWindow();
  if (!window) {
    if (inlineError) throw inlineError;
    return invoke<ReceiptResult>('conversations:save', patch, 'receipt');
  }
  return queueWrite(() => stageWrite(window, patch, async (ticket) => {
    const result = await control<ReceiptResult>('commit', window, ticket, 'receipt');
    observeConversationSnapshot(result, true);
    return result;
  }));
}

export async function checkpointConversations(patch: Partial<StoredConversations>,
  getWindow: () => Promise<SnapshotWindow | undefined>, archive: (saved: StoredConversations) => void,
): Promise<ConversationCheckpointReceipt> {
  const saved = await getReceipt(patch, getWindow);
  const sent = patch.threads?.find(({ id }) => id === patch.activeThreadId);
  const acknowledged = sent && saved.threads.find(({ id }) => id === sent.id);
  // The host rechecks the conversation, thread and activity before archiving.
  // Use the submitted messages only to locate a candidate in the accepted row.
  if (sent && acknowledged && (sent.directory ?? null) === (acknowledged.directory ?? null) &&
      acknowledged.revision >= (sent.revision ?? 0) && acknowledged.revision <= (sent.revision ?? 0) + 1) {
    archive({ version: 1, revision: saved.revision, activeThreadId: sent.id,
      threads: [{ ...sent, revision: acknowledged.revision, workspaceBinding: acknowledged.workspaceBinding }],
      pinned: [], drafts: {} });
  }
  // The catalog needs host-accepted titles and deletion notices. Keep these
  // out of the public receipt, along with all message text and tool records.
  return {
    revision: saved.revision,
    threads: saved.threads.map(({ id, revision, directory, workspaceBinding }) => ({
      id, revision, ...(directory !== undefined ? { directory } : {}),
      ...(workspaceBinding !== undefined ? { workspaceBinding } : {}),
    })),
  };
}
