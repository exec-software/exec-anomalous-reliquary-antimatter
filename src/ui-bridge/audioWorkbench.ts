import {
  AUDIO_ASSET_BYTES, AUDIO_DOCUMENT_BYTES, applyAudioEdits, emptyAudioDocument, validateAudioDocument,
  type AudioDocument, type AudioDocumentView, type AudioEditorAPI,
} from '../api/audioEditor';
import { normalizeLayout, type UniverseLayoutPatch } from '../api/universes';
import { registerDesktopPage } from './chat';
import { desktopWindowAuthority } from './desktopWindow';
import { byteExportChunks, saveBinaryExport } from './binaryExport';
import { blobDataUrl, invoke, requestBridge, subscribe } from './transport';

function requireAudioWindow(): string {
  const owner = desktopWindowAuthority();
  if (!owner) throw new Error('Open the Antimatter desktop window to work on Audio sessions.');
  return owner;
}

export async function readAudioLayout(patch?: UniverseLayoutPatch) {
  const owner = requireAudioWindow();
  const layout = patch === undefined
    ? await invoke('audio-editor:layout', owner)
    : await invoke('audio-editor:layout', owner, patch);
  return normalizeLayout(layout, 'audio');
}

const read: AudioEditorAPI['read'] = async (id) => {
  const result = await invoke<AudioDocumentView>('audio-editor:read', requireAudioWindow(), id);
  return { ...result, document: validateAudioDocument(result.document) };
};

async function waitForAudioPicker<T extends { done: boolean }>(channel: string, owner: string, receipt: string): Promise<T> {
  const until = Date.now() + 300_000;
  while (Date.now() < until) {
    const reply = await invoke<T>(channel, owner, receipt);
    if (reply.done) return reply;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
  }
  throw new Error('The Audio file chooser expired.');
}

async function chooseAudio(documentId: string, revision: number, trackId?: string, start = 0): Promise<AudioDocumentView | null> {
  const owner = requireAudioWindow();
  const receipt = await invoke<string>('audio-editor:source-begin', owner, documentId, revision, trackId ?? '', start);
  const { view } = await waitForAudioPicker<{ done: boolean; view: AudioDocumentView | null }>('audio-editor:source-poll', owner, receipt);
  return view;
}

async function importProject(): Promise<AudioDocumentView | null> {
  const owner = requireAudioWindow();
  const receipt = await invoke<string>('audio-editor:project-open', owner);
  const { view } = await waitForAudioPicker<{ done: boolean; view: AudioDocumentView | null }>('audio-editor:project-poll', owner, receipt);
  return view;
}

async function exportProject(documentId: string, revision: number): Promise<boolean> {
  const owner = requireAudioWindow();
  const receipt = await invoke<string>('audio-editor:project-save', owner, documentId, revision);
  const { saved } = await waitForAudioPicker<{ done: boolean; saved: boolean }>('audio-editor:project-poll', owner, receipt);
  return saved;
}

const WAV_RESPONSE_BYTES = 4 * 1024 * 1024;

async function verifiedAudioResponse(channel: string, args: unknown[], mime: string, signal?: AbortSignal) {
  const response = await requestBridge(channel, args, mime, signal);
  if (!response.ok || response.headers.get('Content-Type')?.split(';', 1)[0] !== mime) {
    const data = await response.json().catch(() => null) as { error?: string } | null;
    throw new Error(data?.error || 'Could not read this WAV source.');
  }
  return response;
}

async function readAssetBytes(documentId: string, assetId: string, size?: number, signal?: AbortSignal): Promise<ArrayBuffer> {
  const owner = requireAudioWindow();
  if (size !== undefined && size <= WAV_RESPONSE_BYTES) {
    const response = await verifiedAudioResponse('audio-editor:source-read', [owner, documentId, assetId], 'audio/wav', signal);
    return response.arrayBuffer();
  }
  const transfer = await invoke<{ id: string; bytes: number; chunkBytes: number }>('audio-editor:source-transfer', owner, documentId, assetId);
  try {
    if (!Number.isSafeInteger(transfer.bytes) || transfer.bytes < 44 || transfer.bytes > AUDIO_ASSET_BYTES
      || transfer.chunkBytes !== WAV_RESPONSE_BYTES || (size !== undefined && size !== transfer.bytes)) {
      throw new Error('The WAV transfer does not match its stored size.');
    }
    const bytes = new Uint8Array(transfer.bytes);
    for (let index = 0, offset = 0; offset < bytes.length; index++, offset += transfer.chunkBytes) {
      const response = await verifiedAudioResponse('audio-editor:source-chunk', [owner, transfer.id, index], 'application/octet-stream', signal);
      const chunk = new Uint8Array(await response.arrayBuffer());
      if (chunk.length !== Math.min(transfer.chunkBytes, bytes.length - offset)) throw new Error('The WAV transfer was incomplete.');
      bytes.set(chunk, offset);
    }
    return bytes.buffer;
  } catch (cause) {
    await invoke('audio-editor:source-discard', owner, transfer.id).catch(() => undefined);
    throw cause;
  }
}

async function commitTimeline(id: string, revision: number, next: AudioDocument): Promise<AudioDocumentView> {
  const owner = requireAudioWindow();
  const bytes = new TextEncoder().encode(JSON.stringify(next));
  if (bytes.length > AUDIO_DOCUMENT_BYTES) throw new Error('This Audio session exceeds the 2 MiB timeline limit.');
  if (bytes.length < 900 * 1024) return invoke('audio-editor:commit', owner, id, revision, next);
  const receipt = await invoke<string>('audio-editor:timeline-begin', owner, id, revision, bytes.length);
  try {
    let written = 0;
    for (const chunk of byteExportChunks(bytes)) {
      written = await invoke<number>('audio-editor:timeline-chunk', owner, receipt, written, chunk);
    }
    return await invoke('audio-editor:timeline-commit', owner, receipt);
  } catch (cause) {
    await invoke('audio-editor:timeline-discard', owner, receipt).catch(() => undefined);
    throw cause;
  }
}

const unavailable = async (): Promise<never> => {
  throw new Error('This Audio workbench operation is unavailable.');
};

let audioActivityRequest = Promise.resolve();
const recordAudioActivity: AudioEditorAPI['activity'] = (state) => {
  const pending = audioActivityRequest.then(async () => {
    const owner = requireAudioWindow();
    const page = await registerDesktopPage();
    if (!page) throw new Error('Open the Antimatter desktop window to report Audio activity.');
    await invoke<void>('audio-editor:activity', owner, page, state);
  });
  audioActivityRequest = pending.catch(() => {});
  return pending;
};

export const audioWorkbench: AudioEditorAPI = {
  list: async () => {
    const items = await invoke<Awaited<ReturnType<AudioEditorAPI['list']>>>('audio-editor:list', requireAudioWindow());
    return items.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
  },
  create: (options) => {
    const id = crypto.randomUUID();
    return invoke('audio-editor:create', requireAudioWindow(), id, emptyAudioDocument(id, options));
  },
  read,
  edit: async (id, revision, edits) => {
    const { document } = await read(id);
    if (document.revision !== revision) throw new Error('The Audio session changed. Reopen it and try again.');
    return commitTimeline(id, revision, applyAudioEdits(document, edits));
  },
  undo: (id, revision) => invoke('audio-editor:undo', requireAudioWindow(), id, revision),
  redo: (id, revision) => invoke('audio-editor:redo', requireAudioWindow(), id, revision),
  chooseAudio,
  readAsset: async (id, asset) => blobDataUrl(new Blob([await readAssetBytes(id, asset)], { type: 'audio/wav' })),
  readAssetBytes,
  remove: async (id, revision) => {
    const items = await invoke<Awaited<ReturnType<AudioEditorAPI['remove']>>>('audio-editor:remove', requireAudioWindow(), id, revision);
    return items.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
  },
  importAudio: unavailable,
  importDocument: unavailable,
  exportDocument: unavailable,
  importProject,
  exportProject,
  exportWav: (documentId, revision, bytes) => saveBinaryExport('audio-editor:export-wav',
    requireAudioWindow(), [documentId, revision], bytes.length, byteExportChunks(bytes)),
  activity: recordAudioActivity,
  onChanged: (callback) => subscribe('audio-editor:changed', callback),
};
