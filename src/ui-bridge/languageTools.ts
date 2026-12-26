import { NATIVE_PROJECT_IPC } from '../api/nativeProject';
import type { NyDocument } from '../api/ny';
import { invoke } from './transport';
import { currentEditorWorkspace } from './workspace';

type Method = 'completion' | 'hover' | 'definition' | 'symbols' | 'diagnostics';
type NativeMethod = Exclude<Method, 'symbols'>;
type LocalMethod = 'completion-local' | 'definition-local' | 'diagnostics-local';
type Reply<T> = { done: false } | { done: true; result: T };

export async function queryNilLanguage<T>(method: Method, document: NyDocument): Promise<T> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');

  const { documents, ...primary } = document;
  const overlays = method === 'diagnostics' || method === 'definition' || method === 'completion';
  const input = overlays
    ? { ...primary, documents: documents?.filter((item) => item.path !== primary.path) }
    : primary;
  const current = () => {
    const editor = currentEditorWorkspace();
    return editor?.root === workspace.root && editor.identity === workspace.identity && editor.threadId === workspace.threadId;
  };
  const deadline = performance.now() + 35_000;
  const read = async (action: Method | LocalMethod, payload: NyDocument): Promise<T> => {
    if (!current()) throw new Error('The Code workspace changed.');
    const receipt = await invoke<string>('nil-language:start', action, workspace.root, workspace.threadId ?? '', workspace.identity, payload);
    while (current() && performance.now() < deadline) {
      const reply = await invoke<Reply<T>>('nil-language:poll', action, receipt);
      if (reply.done && current()) return reply.result;
      await new Promise<void>((resolve) => window.setTimeout(resolve, 65));
    }
    if (!current()) throw new Error('The Code workspace changed.');
    throw new Error('The NIL language tools did not answer the query.');
  };
  if (!overlays) return read(method, input);
  const fallback = `${method}-local` as const;
  try {
    const result = await read(method, input);
    if (method === 'diagnostics' || !Array.isArray(result) || result.length > 0 || !current()) return result;
    return await read(fallback, primary).catch(() => result);
  } catch (error) {
    if (!current()) throw error;
    return read(fallback, primary).catch(() => { throw error; });
  }
}

export async function queryNativeLanguage<T>(method: NativeMethod, document: NyDocument): Promise<T> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');
  const { documents, ...primary } = document;
  const input = { ...primary, documents: documents?.filter((item) => item.path !== primary.path) };
  const deadline = performance.now() + 35_000;
  const receipt = await invoke<string>('native-project:language-start', method, input, workspace.root, workspace.threadId ?? '', workspace.identity);
  while (currentEditorWorkspace() === workspace && performance.now() < deadline) {
    const reply = await invoke<Reply<T>>('native-project:language-poll', receipt);
    if (reply.done && currentEditorWorkspace() === workspace) return reply.result;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 65));
  }
  if (currentEditorWorkspace() !== workspace) throw new Error('The Code workspace changed.');
  throw new Error('The native language tools did not answer the query.');
}

export async function restartNativeLanguage(): Promise<void> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');
  await invoke(NATIVE_PROJECT_IPC.restart, workspace.root, workspace.threadId ?? '', workspace.identity);
  if (currentEditorWorkspace() !== workspace) throw new Error('The Code workspace changed.');
}
