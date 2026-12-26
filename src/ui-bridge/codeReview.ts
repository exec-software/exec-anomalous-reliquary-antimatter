import type { CodeReview, CodeReviewAPI, CodeReviewSummary } from '../api/codeReview';
import { emitCodeReviewChanged, invoke, subscribe } from './transport';

type ReviewWork = { done: true; result: CodeReview } | { done: false; receipt?: string };

async function write(operation: 'code-review:create' | 'code-review:mutate', workspace: string, ...args: unknown[]) {
  let work = await invoke<ReviewWork>(operation, workspace, ...args);
  const receipt = work.done ? undefined : work.receipt;
  const deadline = performance.now() + 30_000;
  while (!work.done && receipt && performance.now() < deadline) {
    await new Promise<void>((resolve) => window.setTimeout(resolve, 45));
    work = await invoke<ReviewWork>('code-review:poll', workspace, receipt);
  }
  if (!work.done) throw new Error('This Code Review capture expired.');
  emitCodeReviewChanged({ workspace: work.result.workspace, reviewId: work.result.id });
  return work.result;
}

export const codeReviewBridge: CodeReviewAPI = {
  list: (workspace) => invoke<CodeReviewSummary[]>('code-review:list', workspace),
  create: (workspace, input) => write('code-review:create', workspace, input),
  read: (workspace, id) => invoke<CodeReview>('code-review:read', workspace, id),
  mutate: (workspace, id, revision, mutation) => write('code-review:mutate', workspace, id, revision, mutation),
  onChanged: (callback) => subscribe('code-review:changed', callback),
  watchChanges: (workspace, callback) => {
    let active = true;
    let generation = 0;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        if (document.visibilityState === 'hidden') return;
        const observed = await invoke<number>('code-review:change-generation', workspace);
        if (active && generation !== observed) {
          generation = observed;
          callback();
        }
      } catch { /* The workspace can close while a check is in progress. */ }
      finally { if (active) timer = window.setTimeout(refresh, 1_500); }
    };
    void refresh();
    return () => { active = false; window.clearTimeout(timer); };
  },
};
