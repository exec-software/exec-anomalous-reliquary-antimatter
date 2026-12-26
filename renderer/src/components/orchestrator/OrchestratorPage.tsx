import { useEffect, useState } from 'react';
import { Check, CircleStop, Clock, Play, RotateCw, TriangleAlert, Waypoints, X } from 'lucide-react';
import type { OrchestratorSnapshot, WorkflowPlan, WorkflowReport } from '../../types';
import { formatElapsedSeconds } from '../../lib/duration';
import { formatSeconds } from '../../lib/telemetry';
import { AtomIndicator } from '../status/AtomIndicator';

interface Props {
  embedded?: boolean;
  onClose: () => void;
}

const card = 'rounded-xl border border-line bg-surface-2 p-3';
const button =
  'flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-[11px] text-ink-2 transition hover:border-primary/60 hover:text-ink disabled:opacity-40';

const elapsed = (since: number) => formatSeconds(Math.max(0, (Date.now() - since) / 1000));

export function OrchestratorPage({ onClose, embedded = false }: Props) {
  const [snapshot, setSnapshot] = useState<OrchestratorSnapshot | null>(null);
  const [workflow, setWorkflow] = useState<WorkflowReport | null>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [changing, setChanging] = useState(false);
  const [plan, setPlan] = useState<{ kind: string; result: WorkflowPlan } | null>(null);
  const [planError, setPlanError] = useState('');
  const [planning, setPlanning] = useState(false);

  useEffect(() => {
    let alive = true;
    let loading = false;
    const refresh = async () => {
      if (loading) return;
      loading = true;
      try {
        const orchestrator = window.electronAPI.orchestrator;
        const [report, current] = await Promise.all([orchestrator.workflow(), orchestrator.snapshot()]);
        if (alive) {
          setWorkflow(report);
          setSnapshot(current);
          setLoadError('');
        }
      } catch {
        if (alive) {
          setWorkflow(null);
          setLoadError('Could not load the workflow report.');
        }
      } finally {
        loading = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  const config = workflow?.config ?? null;
  const active = snapshot?.active ?? false;
  const stoppingHooks = (snapshot?.stoppingHooks ?? 0) > 0;
  const running = snapshot?.running ?? [];
  const retrying = snapshot?.retrying ?? [];
  const trackerKind = config?.tracker.kind;
  const linear = trackerKind === 'linear';
  const snitch = trackerKind === 'snitch';
  const source = linear ? 'Linear' : snitch ? 'Snitch' : 'local';
  const canPreview = workflow?.ok && (trackerKind === 'file' || linear || snitch);
  const canRun = workflow?.ok && (trackerKind === 'file' || linear || snitch);
  const error = actionError || snapshot?.problem || loadError;
  const issuePlan = workflow?.path && plan?.result.path === workflow.path && plan.kind === trackerKind &&
    (!linear || plan.result.endpoint === config?.tracker.endpoint) ? plan.result : null;

  async function run(action: 'start' | 'tick' | 'stop') {
    setChanging(true);
    setActionError('');
    try {
      setSnapshot(await window.electronAPI.orchestrator[action]());
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : 'Could not update the workflow.');
    } finally {
      setChanging(false);
    }
  }

  async function previewPlan() {
    setPlanning(true);
    setPlan(null);
    setPlanError('');
    try {
      const orchestrator = window.electronAPI.orchestrator;
      const result = await (linear ? orchestrator.linearPlan() : snitch ? orchestrator.snitchPlan() : orchestrator.plan());
      setPlan({ kind: linear ? 'linear' : snitch ? 'snitch' : 'file', result });
    } catch (cause) {
      setPlanError(cause instanceof Error ? cause.message : 'Could not preview the issue plan.');
    } finally {
      setPlanning(false);
    }
  }

  return (
    <div className={embedded ? 'relative bg-surface' : 'absolute inset-0 overflow-y-auto bg-surface'}>
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-line bg-surface-2 px-4 py-2.5">
        <Waypoints size={16} className="text-primary" />
        <h1 className="text-sm font-semibold text-ink">Orchestrator</h1>
        <span className="text-[11px] text-ink-3">
          {active ? 'active' : stoppingHooks ? 'stopping' : 'stopped'} · {running.length} running · {retrying.length} queued
          {config && ` · poll ${(config.pollIntervalMs / 1000).toFixed(0)}s · max ${config.agent.maxConcurrentAgents}`}
        </span>

        <div className="ml-auto flex items-center gap-1">
          {changing && <AtomIndicator phase="thinking" size={14} />}
          <button type="button" disabled={!canRun || active || stoppingHooks || changing} onClick={() => void run('start')} className={button}>
            <Play size={12} />
            Start
          </button>
          {active ? (
            <button type="button" disabled={changing} onClick={() => void run('tick')} className={button}>
              <RotateCw size={12} />
              Poll now
            </button>
          ) : (
            <button type="button" disabled={!canPreview || planning || changing} onClick={() => void previewPlan()} className={button}>
              <RotateCw size={12} />
              {planning ? (source === 'local' ? 'Reading issue file…' : `Reading ${source}…`) : canPreview ? `Preview ${source} plan` : 'Poll now'}
            </button>
          )}
          <button type="button" disabled={!active || changing} onClick={() => void run('stop')} className={button}>
            <CircleStop size={12} />
            Stop
          </button>
          {!embedded && <button type="button" onClick={onClose} className={button}>
            <X size={12} />
            Done
          </button>}
        </div>
      </header>

      <div className="mx-auto w-full max-w-3xl px-4 py-5">
        <p className="text-xs text-ink-2">
          Runs issues from <code className="font-mono text-[11px]">WORKFLOW.md</code> in separate agent workspaces.
        </p>

        {/* Workflow report. */}
        <section className={`mt-3 ${card}`}>
          <div className="flex flex-wrap items-center gap-2">
            {workflow?.ok ? (
              <Check size={13} className="shrink-0 text-accent" />
            ) : (
              <TriangleAlert size={13} className="shrink-0 text-danger" />
            )}
            <h2 className="text-sm font-semibold text-ink">Workflow</h2>
            <code className="truncate font-mono text-[11px] text-ink-3">{workflow?.path ?? '…'}</code>
          </div>

          {workflow && !workflow.ok && (
            <ul className="mt-2 grid gap-1">
              {workflow.problems.map((problem) => (
                <li key={problem} className="text-[11px] text-danger">
                  {problem}
                </li>
              ))}
            </ul>
          )}

          {config && (
            <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 text-[11px] sm:grid-cols-2">
              {[
                ['tracker', `${config.tracker.kind ?? 'none'} · ${config.tracker.endpoint || '—'}`],
                ['active states', config.tracker.activeStates.join(', ')],
                ['workspaces', config.workspaceRoot],
                ['agents', `${config.agent.maxConcurrentAgents} concurrent · ${config.agent.maxTurns} turns`],
                ['model', `${config.runner.providerId ?? 'first source'} · ${config.runner.model ?? 'first model'}`],
                ['approvals', config.runner.approvalPolicy ?? 'reads and writes only'],
              ].map(([label, value]) => (
                <div key={label} className="min-w-0">
                  <dt className="uppercase tracking-wide text-ink-3">{label}</dt>
                  <dd className="truncate font-mono text-ink-2">{value}</dd>
                </div>
              ))}
            </dl>
          )}
          {planError && canPreview && (
            <p role="alert" className="mt-2 text-[11px] text-danger">{planError}</p>
          )}
        </section>

        {issuePlan && canPreview && (
          <section aria-live="polite" className={`mt-3 ${card}`}>
            <h2 className="text-sm font-semibold text-ink">{source === 'local' ? 'Local issue plan' : `${source} issue plan`}</h2>
            <p className="mt-1 text-[11px] text-ink-3">
              {issuePlan.endpoint} · {issuePlan.promptChars ? 'Workflow prompt validated' : 'Default prompt'}.
              {issuePlan.invalidCount > 0 && ` Skipped ${issuePlan.invalidCount} incomplete records.`}
            </p>
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              {[
                { label: 'Eligible', count: issuePlan.candidateCount, rows: issuePlan.candidates },
                { label: 'Blocked', count: issuePlan.blockedCount, rows: issuePlan.blocked },
              ].map(({ label, count, rows }) => (
                <div key={label}>
                  <h3 className="text-xs font-medium text-ink">{label} ({count})</h3>
                  {rows.length === 0 ? <p className="mt-1 text-[11px] text-ink-3">None</p> : (
                    <ul className="mt-1 grid gap-1">
                      {rows.map((issue, index) => (
                        <li key={`${issue.id}-${index}`} className="text-[11px] text-ink-2">
                          <span className="font-mono text-primary">{issue.identifier}</span> {issue.title}
                          <span className="text-ink-3"> · {issue.state}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  {count > rows.length && <p className="mt-1 text-[11px] text-ink-3">Showing {rows.length} of {count}.</p>}
                </div>
              ))}
            </div>
          </section>
        )}

        {error && (
          <p className="mt-3 flex items-start gap-1.5 text-[11px] text-danger">
            <TriangleAlert size={12} className="mt-0.5 shrink-0" />
            {error}
          </p>
        )}

        {/* Running sessions. */}
        <section className="mt-3">
          <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-3">Running</h2>
          {running.length === 0 ? (
            <p className="rounded-xl border border-dashed border-line px-4 py-5 text-center text-[11px] text-ink-3">
              {active ? 'The loop is active; no issue is running right now.' : 'Nothing running.'}
            </p>
          ) : (
            <div className="grid gap-2">
              {running.map((session) => (
                <div key={session.issueId} className={card}>
                  <div className="flex flex-wrap items-center gap-2">
                    <AtomIndicator phase="streaming" size={14} />
                    <span className="font-mono text-[11px] text-primary">{session.identifier}</span>
                    <span className="min-w-0 flex-1 truncate text-sm text-ink">{session.title}</span>
                    <span className="text-[11px] text-ink-3">{session.phase}</span>
                  </div>
                  <p className="mt-1 text-[11px] text-ink-3">
                    {session.state} · attempt {session.attempt ?? 0} · turn {session.turnCount} · {elapsed(session.startedAt)}
                    {session.sessionId ? ` · ${session.sessionId}` : ''}
                  </p>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Retry queue. */}
        {retrying.length > 0 && (
          <section className="mt-3">
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-3">Queued</h2>
            <div className="grid gap-2">
              {retrying.map((entry) => (
                <div key={entry.issueId} className={`${card} flex flex-wrap items-center gap-2`}>
                  <Clock size={12} className="shrink-0 text-ink-3" />
                  <span className="font-mono text-[11px] text-ink">{entry.identifier}</span>
                  <span className="text-[11px] text-ink-3">
                    attempt {entry.attempt} · due in {formatElapsedSeconds((entry.dueAt - Date.now()) / 1000)}
                  </span>
                  {entry.error && <span className="min-w-0 flex-1 truncate text-[11px] text-danger">{entry.error}</span>}
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Totals. */}
        <section className="mt-3">
          <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-3">Totals</h2>
          <p className="text-[11px] text-ink-2">
            {snapshot?.totals.totalTokens ?? 0} tokens ({snapshot?.totals.inputTokens ?? 0} in ·{' '}
            {snapshot?.totals.outputTokens ?? 0} out) · {formatSeconds(snapshot?.totals.secondsRunning ?? 0)} of agent time
          </p>
        </section>

      </div>
    </div>
  );
}
