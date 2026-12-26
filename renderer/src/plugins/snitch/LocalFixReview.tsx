import { useEffect, useRef, useState } from 'react';
import { CircleX, FileSearch, FlaskConical, Hammer } from 'lucide-react';
import type { SnitchFixReview, SnitchItem } from '../../types';
import { actions } from './store';

const button = 'flex items-center gap-1.5 rounded-md border border-line bg-surface-1 px-2 py-1 text-[11px] hover:border-primary/60 disabled:opacity-40';
const api = () => window.electronAPI.snitch;
const problemText = (error: unknown) => error instanceof Error ? error.message : String(error);

interface Props {
  item: SnitchItem;
  workspace: string | null;
  threadId?: string;
  providerId: string;
  providerName: string;
  modelId: string;
  locked: boolean;
}

export function LocalFixReview({ item, workspace, threadId, providerId, providerName, modelId, locked }: Props) {
  const [path, setPath] = useState('');
  const [pending, setPending] = useState(false);
  const [receipt, setReceipt] = useState('');
  const [review, setReview] = useState<SnitchFixReview | null>(null);
  const [problem, setProblem] = useState('');
  const owner = useRef<{ closed: boolean; receipt: string }>({ closed: false, receipt: '' });
  const detached = window.location.pathname === '/detached.html';
  const qa = item.pipeline.stage === 'qa';
  const selectedPath = qa ? item.localQaPath : path;
  const mayStart = Boolean(workspace && providerId && modelId && !locked && !item.localRunActive);

  useEffect(() => {
    const windowOwner = { closed: false, receipt: '' };
    owner.current = windowOwner;
    return () => {
      windowOwner.closed = true;
      if (windowOwner.receipt) {
        const cancel = qa ? api().stopLocalQa : api().stopLocalFix;
        void cancel(windowOwner.receipt).catch(() => {});
      }
    };
  }, [qa]);

  useEffect(() => {
    if (!receipt || review) return;
    let disposed = false;
    let timer = 0;
    const poll = async () => {
      try {
        const next = await (qa ? api().pollLocalQa(receipt) : api().pollLocalFix(receipt));
        if (disposed || owner.current.receipt !== receipt) return;
        if (!next) timer = window.setTimeout(poll, 300);
        else if ('verdict' in next) {
          owner.current.receipt = '';
          setReceipt('');
          void actions.reload();
        } else setReview(next);
      } catch (error) {
        if (disposed || owner.current.receipt !== receipt) return;
        owner.current.receipt = '';
        setReceipt('');
        void actions.reload().then(() => actions.showFixProblem(item.id, problemText(error)));
      }
    };
    void poll();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
    };
  }, [item.id, receipt, review, qa]);

  async function chooseFile() {
    if (!workspace) return;
    const windowOwner = owner.current;
    setPending(true);
    setProblem('');
    try {
      const selected = await window.electronAPI.workspace.chooseFile({ title: 'Choose the workspace file to review' });
      if (!selected || windowOwner.closed) return;
      const prefix = workspace.endsWith('/') ? workspace : `${workspace}/`;
      if (!selected.startsWith(prefix)) throw new Error('Choose a file inside this confirmed workspace.');
      setPath(selected.slice(prefix.length));
    } catch (error) {
      if (!windowOwner.closed) setProblem(problemText(error));
    } finally {
      if (!windowOwner.closed) setPending(false);
    }
  }

  async function propose() {
    if (!workspace || !item.revision || !selectedPath || !mayStart) return;
    const windowOwner = owner.current;
    setPending(true);
    setProblem('');
    try {
      const request = { kind: item.kind, itemId: item.id, revision: item.revision, workspace, threadId, providerId, modelId };
      const next = await (qa ? api().startLocalQa(request) : api().startLocalFix({ ...request, path }));
      if (windowOwner.closed) {
        await (qa ? api().stopLocalQa(next) : api().stopLocalFix(next));
        return;
      }
      windowOwner.receipt = next;
      setReceipt(next);
    } catch (error) {
      if (!windowOwner.closed) setProblem(problemText(error));
    } finally {
      if (!windowOwner.closed) {
        setPending(false);
        void actions.reload();
      }
    }
  }

  async function settle(apply: boolean) {
    if (!receipt || pending || (apply && (!review || locked))) return;
    const windowOwner = owner.current;
    windowOwner.receipt = '';
    setPending(true);
    setProblem('');
    let handoffProblem = '';
    try {
      if (apply && review) {
        const result = await api().applyLocalFix(receipt, review.id);
        if (!result.advanced) handoffProblem = result.complaint;
      } else {
        await (qa ? api().stopLocalQa(receipt) : api().stopLocalFix(receipt));
      }
    } catch (error) {
      handoffProblem = problemText(error);
      if (!qa) void api().stopLocalFix(receipt).catch(() => {});
    } finally {
      if (!windowOwner.closed) {
        setPending(false);
        setReceipt('');
        setReview(null);
        void actions.reload().then(() => { if (handoffProblem) actions.showFixProblem(item.id, handoffProblem); });
      }
    }
  }

  if (item.localRunActive && !receipt && !problem) return null;
  return (
    <div className="mt-2 space-y-2">
      {problem && <p role="alert" className="text-[11px] text-danger">{problem}</p>}
      {!receipt && workspace && (
        <>
          <p className="break-all text-[10px] text-ink-2">Workspace <code>{workspace}</code></p>
          <p className="break-all text-[10px] text-ink-2">
            {providerId && modelId ? <>Selected model <code>{providerName || providerId} / {modelId}</code></>
              : 'Select a local model in Models.'}
          </p>
          <div className="flex flex-wrap items-center gap-1.5">
            {!qa && (detached ? (
              <input aria-label="Workspace file path" placeholder="Workspace-relative file path" value={path}
                disabled={!mayStart || pending} onChange={(event) => setPath(event.target.value)}
                className="min-w-32 flex-1 rounded border border-line bg-surface-1 px-2 py-1 text-[11px]" />
            ) : (
              <button type="button" className={button} disabled={!mayStart || pending} onClick={() => void chooseFile()}>
                <FileSearch size={12} />
                Choose file
              </button>
            ))}
            <button type="button" className={button} disabled={!mayStart || !selectedPath || pending} onClick={() => void propose()}>
              {qa ? <FlaskConical size={12} /> : <Hammer size={12} />}
              {qa ? 'Run QA' : 'Propose fix'}
            </button>
          </div>
          {selectedPath && (qa || !detached) && <p className="break-all font-mono text-[10px]">{selectedPath}</p>}
          <p className="text-[10px] text-ink-2">{qa
            ? selectedPath ? 'The local model reviews the published file against this issue without running tests.'
              : 'Review and apply a new fix to record the workspace and file version needed for QA.'
            : 'The local model receives the selected file and an excerpt of this saved issue.'}</p>
        </>
      )}
      {!receipt && !workspace && <p className="text-[11px] text-ink-2">Confirm a workspace to {qa ? 'run QA' : 'propose a fix'}.</p>}
      {receipt && !review && <p role="status" className="text-[11px]">{qa ? 'Running QA on' : 'Preparing a proposal for'} {selectedPath}.</p>}
      {review && (
        <section aria-label="Review proposed workspace change" className="space-y-1.5 rounded border border-line bg-surface-0 p-2">
          <h3 className="break-all text-[11px] font-semibold">Review {review.path}</h3>
          <p className="text-[10px] text-ink-2">Before</p>
          <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all rounded bg-danger/10 p-1.5 text-[10px]">{review.before}</pre>
          <p className="text-[10px] text-ink-2">After</p>
          <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all rounded bg-primary/10 p-1.5 text-[10px]">{review.after || '(Remove the matching text)'}</pre>
          <details className="break-all text-[10px] text-ink-2">
            <summary>File digests</summary>
            <div>Before <code>{review.beforeSha256}</code></div>
            <div>After <code>{review.afterSha256}</code></div>
          </details>
        </section>
      )}
      {receipt && (
        <div className="flex flex-wrap gap-1.5">
          {review && <button type="button" className={button} disabled={pending || locked} onClick={() => void settle(true)}>
            Apply reviewed change
          </button>}
          <button type="button" className={button} disabled={pending} onClick={() => void settle(false)}>
            <CircleX size={12} />
            {qa ? 'Stop QA' : review ? 'Discard proposal' : 'Stop proposal'}
          </button>
        </div>
      )}
    </div>
  );
}
