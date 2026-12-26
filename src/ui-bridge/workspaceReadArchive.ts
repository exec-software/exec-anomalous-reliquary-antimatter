import type { StoredConversations } from '../../renderer/src/types';
import { registerDesktopPage } from './chat';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

interface SavedRead {
  owner: string;
  conversationRevision: number;
  threadId: string;
  threadRevision: number;
  messageId: string;
  activityId: string;
}

const minimumOutput = 32 * 1024;
const maximumArchive = 4 * 1024 * 1024 - 4096;
const settledThreads = new Set<string>();
let pending: SavedRead | undefined;
let running = false;
let timer: number | undefined;

function schedule() {
  if (!pending || running || timer !== undefined) return;
  timer = window.setTimeout(promoteSavedRead, 750);
}

async function promoteSavedRead() {
  timer = undefined;
  const entry = pending;
  pending = undefined;
  if (!entry || settledThreads.has(entry.threadId)) return;
  running = true;
  try {
    const page = await registerDesktopPage();
    if (!page || desktopWindowAuthority() !== entry.owner) return;
    const scope = [entry.owner, page, entry.threadId, entry.threadRevision, entry.messageId, entry.activityId] as const;
    const receipt = await invoke<string | null>('conversation:prepare-historical-tool-archive', ...scope, entry.conversationRevision);
    if (receipt && desktopWindowAuthority() !== entry.owner) return;
    if (receipt) await invoke<boolean>('conversation:commit-historical-tool-archive', ...scope, receipt);
    if (settledThreads.size >= 200) {
      const oldest = settledThreads.values().next();
      if (!oldest.done) settledThreads.delete(oldest.value);
    }
    settledThreads.add(entry.threadId);
  } catch {
    // The saved inline copy is authoritative until a fresh checkpoint can publish the archive.
  } finally {
    running = false;
    schedule();
  }
}

export function scheduleWorkspaceReadArchive(snapshot: StoredConversations): void {
  const owner = desktopWindowAuthority();
  const thread = snapshot.threads.find(candidate => candidate.id === snapshot.activeThreadId);
  if (!owner || !thread?.revision || snapshot.revision === undefined || settledThreads.has(thread.id)) return;
  for (const message of thread.messages) {
    if (message.role !== 'assistant' || !Number.isInteger(message.meta?.finishedAt)) continue;
    const tool = message.meta?.tools?.find(candidate => candidate.activityId && candidate.status === 'done'
      && !candidate.awaitingApproval && candidate.tier === 'read' && candidate.serverId === 'antimatter.workspace'
      && candidate.toolName === 'read_file' && (candidate.result?.length ?? 0) >= minimumOutput
      && new Blob([JSON.stringify([candidate.args, candidate.result])]).size <= maximumArchive);
    if (!tool?.activityId) continue;
    pending = { owner, conversationRevision: snapshot.revision, threadId: thread.id, threadRevision: thread.revision,
      messageId: message.id, activityId: tool.activityId };
    schedule();
    return;
  }
}
