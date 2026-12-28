import {
  CHAT_IMPORT_EXTENSIONS, CHAT_IMPORT_LABELS, isExternalChatImportSource,
  type ChatImportPreview, type ChatImportResult, type ChatImportSource, type ChatImportsAPI, type ExternalChatImportSource,
} from '../api/chatImports';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke, publishChatImport, publishImportedSidebar } from './transport';

const sidebarLimit = 1024 * 1024;
const snapshotLimit = 32 * 1024 * 1024;
const projectedSnapshotLimit = 24 * 1024 * 1024;
const directFileLimit = 32 * 1024 * 1024;
const directBatchLimit = 64 * 1024 * 1024;
const transferChunk = 128 * 1024;
const draftLimit = 64 * 1024;
const snapshotRecordLimit = 4000;

function pickFiles(mode: 'files' | 'folder', accept: string, multiple = true): Promise<File[] | null> {
  const input = document.createElement('input');
  input.hidden = true;
  input.type = 'file';
  input.multiple = multiple;
  if (mode === 'folder') {
    if (!('webkitdirectory' in input)) return Promise.reject(new Error('This WebView cannot choose a folder. Use Choose files.'));
    input.webkitdirectory = true;
  } else {
    input.accept = accept;
  }
  document.body.append(input);
  return new Promise((resolve, reject) => {
    const finish = (files: File[] | null) => {
      input.remove();
      resolve(files);
    };
    input.onchange = () => finish(Array.from(input.files ?? []));
    input.oncancel = () => finish(null);
    try { input.click(); }
    catch {
      input.remove();
      reject(new Error('Could not open the chat file picker.'));
    }
  });
}

function objectFields(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function countIds(ids: Iterable<unknown>): Map<string, number> {
  const counts = new Map<string, number>();
  for (const id of ids) if (typeof id === 'string') counts.set(id, (counts.get(id) ?? 0) + 1);
  return counts;
}

function pinText(value: unknown, limit: number): string {
  return typeof value === 'string' ? value.slice(0, limit).replace(/[\uD800-\uDBFF]$/, '') : '';
}

function sourceId(value: unknown, encoder: TextEncoder): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 256
    && !/[\x00-\x1f]/.test(value) && encoder.encode(value).byteLength <= 256;
}

function pinsByThread(rows: unknown[], encoder: TextEncoder) {
  const pins = rows.flatMap(row => {
    const { id, threadId, messageId, snippet, sourceName, createdAt } = objectFields(row);
    if (!sourceId(id, encoder) || !sourceId(threadId, encoder) || !sourceId(messageId, encoder)) return [];
    return [{ id, threadId, messageId, target: JSON.stringify([threadId, messageId]),
      snippet: pinText(snippet, 1000), sourceName: pinText(sourceName, 240),
      createdAt: typeof createdAt === 'number' ? createdAt : 0 }];
  });
  const identifiers = countIds(pins.map(pin => pin.id));
  const targets = countIds(pins.map(pin => pin.target));
  const groups = new Map<string, Omit<(typeof pins)[number], 'target'>[]>();
  for (const { target, ...pin } of pins) {
    if (identifiers.get(pin.id) !== 1 || targets.get(target) !== 1) continue;
    const group = groups.get(pin.threadId);
    if (group) group.push(pin);
    else groups.set(pin.threadId, [pin]);
  }
  return groups;
}

async function readJsonFile(file: File): Promise<Record<string, unknown>> {
  const source = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
  return objectFields(JSON.parse(source));
}

function selectAntimatterFiles(files: File[], folder: boolean) {
  if (!folder) return { snapshot: files[0], sidecars: new Map<string, File>() };
  const snapshots = files.filter(file => {
    const parts = file.webkitRelativePath.split('/');
    return parts.length === 2 && parts[1] === 'conversations.json';
  });
  if (snapshots.length !== 1) throw new Error('Choose the v55 profile folder containing conversations.json.');
  const [snapshot] = snapshots;
  const prefix = snapshot.webkitRelativePath.split('/')[0] + '/tool-activity/';
  const sidecars = new Map<string, File>();
  for (const file of files) {
    if (file.webkitRelativePath === prefix + file.name && file.name.endsWith('.json')) sidecars.set(file.name, file);
  }
  return { snapshot, sidecars };
}

function projectLegacyTools(meta: Record<string, unknown>, sidecar: Record<string, unknown>) {
  const tools = Array.isArray(meta.tools) ? meta.tools : [];
  return tools.flatMap(row => {
    const { activityId, toolName, status, args, result, contentOffset } = objectFields(row);
    if (typeof toolName !== 'string' || !toolName.trim() || toolName.length > 240
      || (status !== 'done' && status !== 'failed' && status !== 'denied')) return [];
    const retained = typeof activityId === 'string' && Object.hasOwn(sidecar, activityId)
      ? objectFields(sidecar[activityId]) : {};
    return [{ toolName, status, contentOffset: typeof contentOffset === 'number' ? contentOffset : undefined,
      args: typeof retained.args === 'string' ? retained.args : typeof args === 'string' ? args : undefined,
      result: typeof retained.result === 'string' ? retained.result : typeof result === 'string' ? result : undefined }];
  });
}

async function prepareAntimatterSnapshot(file: File, sidecars: ReadonlyMap<string, File>): Promise<string[]> {
  if (file.size > snapshotLimit) throw new Error('This conversation snapshot exceeds 32 MiB.');
  let snapshot: Record<string, unknown>;
  try {
    snapshot = await readJsonFile(file);
  } catch {
    throw new Error('Choose a readable Antimatter v55 conversations.json file.');
  }
  const { version, threads } = snapshot;
  if ((version !== 1 && version !== 2) || !Array.isArray(threads) || !threads.length || threads.length > 200) {
    throw new Error('Choose an Antimatter snapshot with version 1 or 2 and up to 200 conversations.');
  }
  const encoder = new TextEncoder();
  const drafts = objectFields(snapshot.drafts);
  const rawPins = Array.isArray(snapshot.pinned) ? snapshot.pinned : [];
  const pinsExceeded = rawPins.length > snapshotRecordLimit;
  const pinGroups = pinsByThread(pinsExceeded ? [] : rawPins, encoder);
  const threadIds = countIds(threads.map(row => objectFields(row).id));
  const chunks: string[] = [];
  let limited = pinsExceeded;
  let limitedToolHistory = false;
  let bytes = 0;
  for (const row of threads) {
    const { id, title, createdAt, updatedAt, pinnedAt, projectId, messages } = objectFields(row);
    const originalDraft = typeof id === 'string' && Object.hasOwn(drafts, id) ? objectFields(drafts[id]).text : null;
    const draft = typeof originalDraft === 'string' && encoder.encode(originalDraft).byteLength <= draftLimit ? originalDraft : '';
    if (typeof originalDraft === 'string' && originalDraft && !draft) limited = true;
    const history = Array.isArray(messages) ? messages : [];
    if (history.length > snapshotRecordLimit) { limited = true; continue; }
    const possiblePins = typeof id === 'string' && threadIds.get(id) === 1 ? pinGroups.get(id) ?? [] : [];
    const pinnedIds = new Set(possiblePins.map(pin => pin.messageId));
    const messageIds = countIds(possiblePins.length ? history.map(entry => objectFields(entry).id) : []);
    const visibleIds = new Set<string>();
    let sidecar = {};
    if (sidecars.size && sourceId(id, encoder) && !/[\ud800-\udfff]/u.test(id) && threadIds.get(id) === 1) {
      const historyFile = sidecars.get(`${encodeURIComponent(id)}.json`);
      if (historyFile) {
        try {
          if (historyFile.size > snapshotLimit) throw new Error('Tool history exceeds the import limit.');
          const saved = await readJsonFile(historyFile);
          if (saved.version !== 1 || !saved.entries || typeof saved.entries !== 'object' || Array.isArray(saved.entries)) {
            throw new Error('Tool history is invalid.');
          }
          sidecar = objectFields(saved.entries);
        } catch { limitedToolHistory = true; }
      }
    }
    let toolCount = 0;
    // Use the existing bounded import transfer for each thread. The Matrix
    // importer validates the whitelisted transcript and owns the actual copy.
    const transcript = {
      id: typeof id === 'string' ? id : null, title: typeof title === 'string' ? title : null,
      createdAt: typeof createdAt === 'number' ? createdAt : null, updatedAt: typeof updatedAt === 'number' ? updatedAt : null,
      ...(typeof projectId === 'string' && projectId.length <= 180 ? { projectId } : {}),
      ...(typeof pinnedAt === 'number' ? { pinnedAt } : {}),
      messages: history.flatMap(entry => {
        const { id: messageId, role, content, meta } = objectFields(entry);
        if ((role !== 'user' && role !== 'assistant') || typeof content !== 'string') return [];
        const fields = objectFields(meta);
        const instant = fields.createdAt;
        let tools: ReturnType<typeof projectLegacyTools> = [];
        if (role === 'assistant' && Array.isArray(fields.tools)) {
          if (fields.tools.length + toolCount > snapshotRecordLimit) limitedToolHistory = true;
          else {
            tools = projectLegacyTools(fields, sidecar);
            toolCount += tools.length;
          }
        }
        if (!content && !tools.length) return [];
        const visible = typeof messageId === 'string' && pinnedIds.has(messageId) && messageIds.get(messageId) === 1 ? messageId : undefined;
        if (visible) visibleIds.add(visible);
        return [{ id: visible, role, content, meta: { createdAt: typeof instant === 'number' ? instant : null,
          tools: tools.length ? tools : undefined } }];
      }),
    };
    if (!transcript.messages.length && !draft) continue;
    const pins = possiblePins.filter(pin => visibleIds.has(pin.messageId));
    const base = { version, limited: false, limitedToolHistory: false, threads: [transcript] };
    const withDraft = { ...base,
      ...(draft && typeof id === 'string' ? { drafts: { [id]: { text: draft } } } : {}),
    };
    let chunk = JSON.stringify(pins.length ? { ...withDraft, pinned: pins } : withDraft);
    const transferSize = (text: string) => encoder.encode(text).byteLength;
    const fits = (text: string) => transferSize(text) <= projectedSnapshotLimit - bytes;
    if (pins.length && !fits(chunk)) {
      limited = true;
      // Original message identifiers are needed only to bind imported pins.
      transcript.messages = transcript.messages.map(message => ({ ...message, id: undefined }));
      chunk = JSON.stringify(withDraft);
    }
    if (draft && transcript.messages.length && !fits(chunk)) {
      limited = true;
      chunk = JSON.stringify(base);
    }
    if (toolCount && !fits(chunk)) {
      limitedToolHistory = true;
      transcript.messages = transcript.messages.map(message => ({ ...message, meta: { ...message.meta,
        tools: message.meta.tools?.map(({ toolName, status, contentOffset }) => ({
          toolName, status, contentOffset, args: undefined, result: undefined,
        })),
      } }));
      chunk = JSON.stringify(base);
    }
    if (!fits(chunk)) {
      limited = true;
      continue;
    }
    chunks.push(chunk);
    bytes += transferSize(chunk);
  }
  if (!chunks.length) throw new Error('No conversations or text drafts fit within the current import limits.');
  // Report coverage without putting the original file or its metadata into a job.
  if (limited) chunks[0] = chunks[0].replace('"limited":false', '"limited":true');
  if (limitedToolHistory) chunks[0] = chunks[0].replace('"limitedToolHistory":false', '"limitedToolHistory":true');
  return chunks;
}

async function transferChatFile(batchId: string, file: File) {
  if (file.size > directFileLimit || file.size === 0) {
    await invoke('chat-import:file', batchId, file.name, '', file.size ? 'oversized' : '');
    return;
  }
  const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  const encoder = new TextEncoder();
  let offset = 0;
  for (let start = 0; start < file.size; start += transferChunk) {
    const end = Math.min(start + transferChunk, file.size);
    let contents: string;
    try {
      const bytes = await file.slice(start, end).arrayBuffer();
      if (bytes.byteLength !== end - start) throw new Error('The selected chat file changed.');
      contents = decoder.decode(bytes, { stream: end < file.size });
    } catch {
      await invoke('chat-import:file', batchId, file.name, '', 'unreadable');
      return;
    }
    if (!contents) continue;
    await invoke('chat-import:chunk', { batchId, filename: file.name, bytes: file.size, offset, contents });
    offset += encoder.encode(contents).byteLength;
  }
}

async function chooseNativeImport(mode: 'folder' | 'defaults', source: ChatImportSource, owner: string): Promise<ChatImportPreview | null> {
  const receipt = await invoke<string>(`chat-import:${mode}-start`, source, owner);
  for (;;) {
    if (desktopWindowAuthority() !== owner) throw new Error('The desktop window changed. Choose the chats again.');
    const result = await invoke<{ done: boolean; preview?: ChatImportPreview | null }>(`chat-import:${mode}-poll`, receipt, owner);
    if (result.done) return result.preview ?? null;
    await new Promise(resolve => window.setTimeout(resolve, 180));
  }
}

async function chooseNativeDefaults(source: ExternalChatImportSource): Promise<ChatImportPreview | null> {
  const owner = desktopWindowAuthority();
  if (!owner || !isExternalChatImportSource(source)) throw new Error('Local chat discovery is unavailable for this source or window.');
  return chooseNativeImport('defaults', source, owner);
}

export const chatImportsBridge: ChatImportsAPI = {
  async databaseAvailable() {
    const owner = desktopWindowAuthority();
    if (!owner) return false;
    const available = await invoke<boolean>('chat-import:database-available', owner);
    return available === true && owner === desktopWindowAuthority();
  },
  get chooseDefaults() {
    return desktopWindowAuthority() ? chooseNativeDefaults : undefined;
  },
  async choose({ source, mode }) {
    const owner = desktopWindowAuthority();
    if (mode === 'folder' && owner) return chooseNativeImport('folder', source, owner);
    if (source === 'antimatter') {
      const picked = await pickFiles(mode, '.json', mode === 'folder');
      if (!picked?.length) return null;
      const { snapshot: file, sidecars } = selectAntimatterFiles(picked, mode === 'folder');
      const chunks = await prepareAntimatterSnapshot(file, sidecars);
      const receipt = await invoke<string>('chat-import:begin', { source, mode: 'files', fileCount: chunks.length });
      try {
        for (const chunk of chunks) await transferChatFile(receipt, new File([chunk], file.name));
        const preview = await invoke<ChatImportPreview>('chat-import:preview', receipt);
        return { ...preview, fileCount: 1 };
      } catch (failure) {
        await invoke('chat-import:discard', receipt).catch(() => undefined);
        throw failure;
      }
    }
    // Claude's conversations.json is a direct export. Its session directories also contain unrelated JSON.
    const extensions = (mode === 'folder' && source === 'claude' ? ['jsonl'] : CHAT_IMPORT_EXTENSIONS[source])
      .map((extension) => `.${extension}`);
    const picked = await pickFiles(mode, extensions.join(','));
    if (!picked?.length) return null;
    const files = picked.filter((file) => extensions.some((extension) => file.name.toLowerCase().endsWith(extension)));
    if (!files.length) throw new Error(`Choose ${CHAT_IMPORT_LABELS[source]} files (${extensions.join(', ')}).`);
    if (files.length > 200) throw new Error('Choose no more than 200 chat files per batch.');
    if (files.reduce((bytes, file) => bytes + (file.size <= directFileLimit ? file.size : 0), 0) > directBatchLimit) {
      throw new Error('This batch exceeds 64 MiB. Choose fewer chat files.');
    }

    const receipt = await invoke<string>('chat-import:begin', { source, mode, fileCount: files.length });
    try {
      for (const file of files) await transferChatFile(receipt, file);
      const preview = await invoke<ChatImportPreview>('chat-import:preview', receipt);
      if (mode === 'files' && picked.length !== files.length) {
        preview.warnings.push(`Skipped files with unsupported extensions. Choose ${extensions.join(' or ')} files.`);
      }
      return preview;
    } catch (failure) {
      await invoke('chat-import:discard', receipt).catch(() => undefined);
      throw failure;
    }
  },
  async chooseSidebar(batchId) {
    const [file] = await pickFiles('files', '.json', false) ?? [];
    if (!file) return false;
    if (file.size > sidebarLimit) throw new Error('The Antimatter sidebar file exceeds 1 MiB.');
    let contents: string;
    try {
      contents = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      throw new Error('Choose a readable Antimatter v55 sidebar.json file.');
    }
    // Split by Unicode code point so a transfer can never break an encoded character.
    const chunks = contents.match(/[\s\S]{1,65536}/gu);
    if (!chunks) throw new Error('Choose an Antimatter v55 sidebar.json file.');
    const encoder = new TextEncoder();
    let offset = 0;
    for (const [index, chunk] of chunks.entries()) {
      await invoke('chat-import:sidebar', { batchId, offset, contents: chunk, complete: index + 1 === chunks.length });
      offset += encoder.encode(chunk).byteLength;
    }
    return true;
  },
  async commit(options) {
    const result = await invoke<ChatImportResult>('chat-import:commit', options);
    if (result.sidebarRevision !== undefined || result.sidebarPending) publishImportedSidebar(result.sidebarRevision);
    if (result.importedThreadIds.length) await publishChatImport(result.importedThreadIds).catch(() => undefined);
    return result;
  },
  async discard(batchId) {
    await invoke('chat-import:discard', batchId);
  },
};
