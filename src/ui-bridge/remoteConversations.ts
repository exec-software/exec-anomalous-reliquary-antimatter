import { desktopWindowAuthority } from './desktopWindow';
import { registerDesktopPage } from './chat';
import { loadConversationSelection, loadConversationSnapshot } from './conversationSnapshots';
import { invoke, subscribe } from './transport';

type Listener = Parameters<Window['electronAPI']['onConversationsChanged']>[0];
interface Cursor {
  epoch: string;
  sequence: number;
}

interface Changes {
  cursor: Cursor;
  reset: boolean;
  changes: { threadId: string; kind: 'create' | 'rename' | 'pin' | 'model' | 'delete' | 'turn' }[];
}

export function observeConversationChanges(listener: Listener): () => void {
  const unsubscribe = subscribe('conversations:changed', listener);
  let cursor: Cursor = { epoch: '', sequence: 0 };
  let timer: number | undefined;
  let started = false;
  let stopped = false;

  async function poll(): Promise<void> {
    const authority = desktopWindowAuthority();
    let delay = 2500;
    try {
      if (!authority) return;
      const update = await invoke<Changes>('remote:conversation-changes', authority, cursor.epoch, cursor.sequence);
      delay = update.cursor.epoch ? 500 : 2500;
      if (stopped) return;
      const reset = update.reset && (cursor.epoch !== '' || update.cursor.epoch !== '');
      if (reset || update.changes.length) {
        const page = await registerDesktopPage();
        if (stopped || !page) return;
        const context = { owner: authority, page };
        const partial = !reset && !update.changes.some((change) => change.kind === 'delete');
        const stored = partial
          ? await loadConversationSelection(context, [...new Set(update.changes.map((change) => change.threadId))])
          : await loadConversationSnapshot(context);
        if (stopped || desktopWindowAuthority() !== authority) return;
        const revision = stored.revision ?? 0;
        if (reset) {
          listener({ change: { kind: 'conflict', revision }, stored });
        } else {
          for (const change of update.changes) listener({ change: { ...change, revision }, stored, partial });
        }
      }
      cursor = update.cursor;
    } catch {
      // Retain the cursor so a transient request or snapshot error can be retried.
    } finally {
      if (!stopped) timer = window.setTimeout(() => void poll(), delay);
    }
  }

  const start = () => {
    if (started || !desktopWindowAuthority()) return;
    started = true;
    void poll();
  };
  window.addEventListener('antimatter:desktop-window-ready', start);
  start();
  return () => {
    stopped = true;
    window.removeEventListener('antimatter:desktop-window-ready', start);
    window.clearTimeout(timer);
    unsubscribe();
  };
}
