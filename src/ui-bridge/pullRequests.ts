import type { PullRequestDetail, PullRequestListState } from '../main/pullRequests';
import { invoke } from './transport';

type Scope = [workspace: string, threadId: string, identity: string];
type WorkspaceStatus = {
  path: string;
  confirmed: boolean;
  available: boolean;
  identity: string;
};
type Reply<T> = { done: true; result: T } | { done: false };
type Started<T> = Extract<Reply<T>, { done: true }> | { done: false; receipt: string };

const scopeError = 'This chat’s folder changed. Reopen Pull requests to use its current folder.';

async function confirmedScope(workspace: string, threadId: string): Promise<Scope> {
  const status = await invoke<WorkspaceStatus>('mcp:workspaceState', threadId);
  if (!status.confirmed || !status.available || status.path !== workspace || !status.identity) {
    throw new Error(scopeError);
  }
  return [status.path, threadId, status.identity];
}

async function readJob<T>(
  channel: 'pull-requests:list' | 'pull-requests:read',
  args: [] | Scope | [...Scope, number],
  signal: AbortSignal,
): Promise<T> {
  const deadline = performance.now() + 65_000;
  signal.throwIfAborted();
  const started = await invoke<Started<T>>(channel, ...args);
  if (started.done) {
    signal.throwIfAborted();
    return started.result;
  }

  let finished = false;
  try {
    while (performance.now() < deadline) {
      signal.throwIfAborted();
      const reply = await invoke<Reply<T>>('pull-requests:poll', started.receipt);
      if (reply.done) {
        finished = true;
        signal.throwIfAborted();
        return reply.result;
      }
      await new Promise<void>((resolve) => window.setTimeout(resolve, 100));
    }
    throw new Error('GitHub CLI did not finish reading pull requests in time.');
  } finally {
    if (!finished) void invoke('pull-requests:cancel', started.receipt).catch(() => undefined);
  }
}

export const pullRequestsBridge = {
  async list(workspace: string | null, threadId: string | null, signal: AbortSignal) {
    const args: [] | Scope = workspace && threadId ? await confirmedScope(workspace, threadId) : [];
    return readJob<PullRequestListState>('pull-requests:list', args, signal);
  },
  async read(workspace: string | null, number: number, threadId: string | null, signal: AbortSignal) {
    if (!workspace || !threadId) throw new Error(scopeError);
    const scope = await confirmedScope(workspace, threadId);
    return readJob<PullRequestDetail>('pull-requests:read', [...scope, number], signal);
  },
};
