import type { FileContent, FileEntry, FilePickerOptions } from '../../renderer/src/types';
import type { ConversationWorkspaceState } from '../api/conversationWorkspace';
import { chooseFolderPath } from '../../renderer/src/environment/FolderPathDialog';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke, publishWorkspaceChange } from './transport';

type Picker = { mode: 'native' | 'path'; id: string };
type PickerStatus = { done: boolean; path: string | null };
type FolderSelection = { id: string; path: string };
type OpenWorkspace = { root: string; identity: string; entries: FileEntry[] };

let activeEditor: { root: string; identity: string; threadId?: string } | undefined;
let opening = 0;
const saveChunkSize = 64 * 1024;
const maxFileBytes = 4 * 1024 * 1024;

export function currentEditorWorkspace(): Readonly<typeof activeEditor> {
  return activeEditor;
}

async function selectFolder(threadId?: string, purpose?: 'code' | 'project'): Promise<FolderSelection | null> {
  const codeOwner = purpose === 'code' ? desktopWindowAuthority() : undefined;
  const { mode, id } = codeOwner
    ? await invoke<Picker>('workspace:begin-pick', threadId, purpose, codeOwner)
    : await invoke<Picker>('workspace:begin-pick', threadId, purpose);
  if (mode === 'path') {
    const path = await chooseFolderPath(() => {
      void fetch('/api/bridge', {
        method: 'POST',
        mode: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ channel: 'workspace:finish-pick', args: [id, null] }),
        keepalive: true,
      }).catch(() => {});
    }, purpose === 'project');
    const selected = await invoke<string | null>('workspace:finish-pick', id, path);
    return selected ? { id, path: selected } : null;
  }
  for (;;) {
    const result = codeOwner
      ? await invoke<PickerStatus>('workspace:poll-pick', id, purpose, codeOwner)
      : await invoke<PickerStatus>('workspace:poll-pick', id);
    if (result.done) return result.path ? { id, path: result.path } : null;
    await new Promise((resolve) => window.setTimeout(resolve, 180));
  }
}

export async function chooseWorkspace(threadId?: string): Promise<string | null> {
  const path = (await selectFolder(threadId))?.path ?? null;
  if (path && threadId) await publishWorkspaceChange(threadId);
  return path;
}

export async function chooseWorkspaceFile(options?: FilePickerOptions): Promise<string | null> {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Native file selection is available in the desktop window.');
  const id = await invoke<string>('workspace:choose-file', options ?? null, authority);
  for (;;) {
    const result = await invoke<PickerStatus>('workspace:poll-file', id, authority);
    if (result.done) return result.path;
    await new Promise((resolve) => window.setTimeout(resolve, 180));
  }
}

export async function chooseProjectParent(): Promise<string | null> {
  return (await selectFolder(undefined, 'project'))?.id ?? null;
}

export async function bindWorkspace(threadId: string, directory: string): Promise<string> {
  const path = await invoke<string>('workspace:set-directory', threadId, directory);
  await publishWorkspaceChange(threadId);
  return path;
}

export async function confirmWorkspace(threadId?: string, expectedPath?: string): Promise<ConversationWorkspaceState> {
  const state = await invoke<ConversationWorkspaceState>('mcp:confirmWorkspace', threadId, expectedPath);
  if (threadId) await publishWorkspaceChange(threadId);
  return state;
}

export async function openWorkspace(directory: string | null, threadId?: string): Promise<OpenWorkspace> {
  const request = ++opening;
  const result = await invoke<OpenWorkspace>('env:open', directory, threadId);
  if (request === opening) activeEditor = { root: result.root, identity: result.identity, threadId };
  return result;
}

function fileOperation<T>(channel: string, path: string, ...args: unknown[]): Promise<T> {
  const session = activeEditor;
  if (!session) return Promise.reject(new Error('Open a workspace folder before accessing its files.'));
  return invoke<T>(channel, path, session.root, session.threadId, session.identity, ...args);
}

async function writeFile(path: string, text: string, expected?: { root: string; revision: string }): Promise<FileContent> {
  if (text.length <= saveChunkSize) return fileOperation('env:write', path, text, expected);
  const encoder = new TextEncoder();
  const size = encoder.encode(text).byteLength;
  if (size > maxFileBytes) {
    throw new Error('Code saves require UTF-8 text no larger than 4 MiB.');
  }
  // The HTTP bridge has a 1 MiB request limit. Bound the JSON expansion of
  // each request and leave surrogate pairs together across chunk boundaries.
  const receipt = await fileOperation<string>('env:write-start', path, expected, size);
  try {
    let offset = 0;
    for (let start = 0; start < text.length;) {
      let end = Math.min(text.length, start + saveChunkSize);
      const tail = text.charCodeAt(end - 1);
      if (end < text.length && tail >= 0xd800 && tail <= 0xdbff) end--;
      const chunk = text.slice(start, end);
      await invoke('env:write-chunk', receipt, offset, chunk);
      offset += encoder.encode(chunk).byteLength;
      start = end;
    }
    return await invoke('env:write-commit', receipt);
  } catch (error) {
    await invoke('env:write-cancel', receipt).catch(() => {});
    throw error;
  }
}

export const editorFiles = {
  chooseFolder: async () => (await selectFolder(undefined, 'code'))?.path ?? null,
  open: openWorkspace,
  list: (directory: string) => fileOperation<FileEntry[]>('env:list', directory),
  read: (path: string) => fileOperation<FileContent>('env:read', path),
  write: writeFile,
  create: (path: string, kind: 'file' | 'directory') => fileOperation<FileEntry>('env:create', path, kind),
  rename: (from: string, to: string) => fileOperation<FileEntry>('env:rename', from, to),
  remove: (path: string) => fileOperation<void>('env:delete', path),
  unchanged: (path: string, modified: number) => fileOperation<boolean>('env:unchanged', path, modified),
};
