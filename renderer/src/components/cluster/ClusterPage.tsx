import { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, Cpu, Link, Play, RefreshCw, RotateCcw, Server, Square, X } from 'lucide-react';
import type { ClusterAPI, ClusterEngine, ClusterEngineAction, ClusterNode, ClusterSnapshot } from '../../../../src/api/cluster';
import { ConfirmDialog } from '../ConfirmDialog';

const button = 'inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:bg-surface-3 disabled:opacity-40';
const bytes = (value: number | null | undefined) => value == null ? '—' : value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(1)} GiB` : `${(value / 1024 ** 2).toFixed(1)} MiB`;
const percent = (value: number | null | undefined) => value == null ? '—' : `${Math.round(value * 100)}%`;
const uptime = (value: number | null | undefined) => value == null ? '—' : value >= 86400 ? `${Math.floor(value / 86400)}d ${Math.floor(value % 86400 / 3600)}h` : `${Math.floor(value / 3600)}h ${Math.floor(value % 3600 / 60)}m`;

type EngineAction = ClusterEngineAction['action'];
type ConfirmedEngineAction = Exclude<EngineAction, 'start'>;

const pairedEngineControls = (snapshot: ClusterSnapshot): boolean => snapshot.engineControlsAvailable ?? !snapshot.inventoryOnly;
const showEngineControls = (snapshot: ClusterSnapshot, node: ClusterNode): boolean =>
  node.local ? snapshot.localEngineControlsAvailable ?? pairedEngineControls(snapshot) : pairedEngineControls(snapshot);
const hasEngineInventory = (node: ClusterNode): boolean =>
  node.engines != null && (node.local || (!node.errors.engines && !node.errors.inventory));
const hasEngineGrant = (node: ClusterNode): boolean =>
  node.scopes.includes('manage-engines') || node.scopes.includes('manage-vulkan');
const canInterruptEngine = (node: ClusterNode, engine: ClusterEngine): boolean =>
  node.local || (engine.id === 'bundled-beholdd' && node.scopes.includes('interrupt-engines'));

function canChangeEngine(snapshot: ClusterSnapshot, node: ClusterNode, engine: ClusterEngine, action: EngineAction, canInterrupt = false): boolean {
  const permitted = engine.id === 'bundled-beholdd' ? node.scopes.includes('manage-engines')
    : engine.id === 'bundled-llama-vulkan' && (node.local || node.scopes.includes('manage-vulkan'));
  if (!showEngineControls(snapshot, node) || !hasEngineInventory(node)
    || !permitted || engine.ownership === 'external'
    || engine.busy && (action === 'start' || !canInterrupt)) return false;
  return action === 'start' ? !engine.running && !engine.ready && engine.startable
    : engine.running && engine.ready && engine.ownership === 'app';
}

function Meter({ label, used, total }: { label: string; used: number | null | undefined; total: number | null | undefined }) {
  const ratio = used != null && total != null && total > 0 ? Math.min(1, Math.max(0, used / total)) : null;
  return <div className="min-w-0"><p className="flex justify-between gap-2 text-xs"><span className="text-ink-3">{label}</span><span className="text-ink-2">{bytes(used)} / {bytes(total)}</span></p>
    <div className="mt-2 h-1.5 overflow-hidden rounded bg-surface-3"><div className="h-full bg-accent" style={{ width: `${(ratio ?? 0) * 100}%` }} /></div>
  </div>;
}

export function ClusterPage({ api, onClose, onOpenPairing }: { api: ClusterAPI; onClose(): void; onOpenPairing(): void }) {
  const [snapshot, setSnapshot] = useState<ClusterSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshError, setRefreshError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<{ node: ClusterNode; engine: ClusterEngine; operation: ConfirmedEngineAction } | null>(null);
  const alive = useRef(true);
  const pending = useRef(false);
  const acting = useRef(false);
  const engineRevision = useRef(0);
  const refresh = useCallback(async () => {
    if (pending.current || acting.current) return;
    const requested = engineRevision.current;
    pending.current = true; setLoading(true);
    try {
      const next = await api.snapshot();
      if (alive.current && requested === engineRevision.current) { setSnapshot(next); setRefreshError(''); }
    } catch {
      if (alive.current && requested === engineRevision.current) setRefreshError('Could not refresh the cluster.');
    } finally { pending.current = false; if (alive.current) setLoading(false); }
  }, [api]);
  useEffect(() => {
    alive.current = true; void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, 3000);
    const visible = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange', visible);
    return () => { alive.current = false; window.clearInterval(timer); document.removeEventListener('visibilitychange', visible); };
  }, [refresh]);
  const action = async (nodeKey: string, serverId: ClusterEngine['id'], operation: EngineAction, reviewedInterruption = false) => {
    if (acting.current) return;
    setConfirm(null);
    const node = snapshot?.nodes.find((item) => item.key === nodeKey);
    const engine = node?.engines?.find((item) => item.id === serverId);
    const canInterrupt = !!node && !!engine && reviewedInterruption && canInterruptEngine(node, engine);
    if (!snapshot || !node || !engine || !canChangeEngine(snapshot, node, engine, operation, canInterrupt)) {
      setActionError('The selected engine is no longer available for this action.');
      return;
    }
    acting.current = true;
    // A snapshot already in flight may predate the engine action's result.
    engineRevision.current += 1;
    setBusy(true); setActionError('');
    try {
      const engines = await api.action(nodeKey, { requestId: crypto.randomUUID(), serverId, action: operation, force: canInterrupt && engine.busy });
      if (alive.current) setSnapshot((current) => current ? { ...current, nodes: current.nodes.map((item) => item.key === nodeKey ? { ...item, engines } : item) } : current);
    } catch (cause) {
      if (alive.current) setActionError((cause instanceof Error ? cause.message : 'The engine action failed.').replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, ''));
    } finally {
      acting.current = false;
      if (alive.current) { setBusy(false); void refresh(); }
    }
  };
  const vitalsAvailable = !!snapshot && (snapshot.vitalsAvailable ?? !snapshot.inventoryOnly);
  const engineControlsAvailable = !!snapshot && pairedEngineControls(snapshot);
  const error = actionError || refreshError;
  return <div className="absolute inset-0 flex flex-col bg-surface">
    <header className="flex flex-wrap items-center gap-2 border-b border-line px-5 py-3"><Server size={17} className="text-primary" /><h1 className="mr-auto text-sm font-semibold">Cluster</h1>
      <button type="button" className={button} onClick={onOpenPairing}><Link size={13} />Pair nodes</button>
      <button type="button" className={button} disabled={loading || busy} onClick={() => void refresh()}><RefreshCw size={13} className={loading ? 'animate-spin' : ''} />Refresh</button>
      <button type="button" className={button} onClick={onClose}><X size={13} />Done</button></header>
    <div className="min-h-0 flex-1 overflow-y-auto p-5"><div className="mx-auto max-w-6xl space-y-5">
      <p className="text-xs text-ink-3">{engineControlsAvailable
        ? 'Paired nodes share only the permissions granted during pairing. Beholdd and Vulkan controls are granted separately.'
        : vitalsAvailable ? 'Paired nodes share only the permissions granted during pairing.'
        : 'Paired nodes with inventory access share accelerator capacity and prepared checkpoints.'}</p>
      {error && <p role="alert" className="rounded border border-danger/40 bg-danger/5 p-3 text-xs text-danger">{error}</p>}
      {!snapshot && <p role="status" className="text-sm text-ink-3">{loading ? 'Reading cluster…' : 'No cluster data available.'}</p>}
      <div className="grid gap-4 xl:grid-cols-2">{snapshot?.nodes.map((node) => <article key={node.key} className="rounded-xl border border-line bg-surface-2 p-4">
        <header className="flex flex-wrap items-center gap-2"><Server size={16} className="text-primary" /><h2 className="min-w-0 flex-1 truncate text-sm font-semibold">{node.name}</h2>
          <span className="text-[11px] text-ink-3">{node.local ? 'This computer' : Object.keys(node.errors).length
            ? 'Connection issue' : !node.report && !node.vitals && node.engines == null ? 'Awaiting report' : 'Connected'}</span></header>
        {!node.local && <p className="mt-1 break-all font-mono text-[11px] text-ink-3">{node.key}</p>}
        {vitalsAvailable && <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div><p className="flex items-center gap-1.5 text-xs text-ink-3"><Cpu size={13} />CPU</p><p className="mt-1 text-lg text-ink">{percent(node.vitals?.cpuUsage)} <span className="text-xs text-ink-3">{node.vitals?.cpuCores == null ? '' : `${node.vitals.cpuCores} cores`}</span></p></div>
          <div><p className="flex items-center gap-1.5 text-xs text-ink-3"><Activity size={13} />Uptime</p><p className="mt-1 text-lg text-ink">{uptime(node.vitals?.uptimeSeconds)}</p></div>
          <Meter label="Memory" used={node.vitals?.memoryUsed} total={node.vitals?.memoryTotal} />
          <div><p className="text-xs text-ink-3">Network</p><p className="mt-1 text-xs text-ink-2">↓ {bytes(node.vitals?.networkRx)}/s · ↑ {bytes(node.vitals?.networkTx)}/s</p></div>
        </div>}
        {node.vitals?.gpus.map((gpu, index) => <div key={index} className="mt-4 border-t border-line pt-3"><p className="mb-2 flex flex-wrap justify-between gap-2 text-xs"><span className="text-ink">{gpu.name}</span><span className="text-ink-3">{percent(gpu.usage)} · {gpu.celsius == null ? '—' : `${gpu.celsius.toFixed(0)}°C`} · {gpu.watts == null ? '—' : `${gpu.watts.toFixed(0)} W`}</span></p><Meter label="GPU memory" used={gpu.memoryUsed} total={gpu.memoryTotal} /></div>)}
        {!node.vitals && node.report?.accelerators.map((gpu, index) => <div key={index} className="mt-3"><Meter label={gpu.name} used={gpu.memoryTotal != null && gpu.memoryFree != null ? gpu.memoryTotal - gpu.memoryFree : null} total={gpu.memoryTotal} /></div>)}
        {vitalsAvailable && !node.local && !node.scopes.includes('vitals') && <p className="mt-3 text-xs text-ink-3">Detailed vitals require a new pairing with vitals access.</p>}
        {node.vitals && node.vitals.disks.length > 0 && <details className="mt-3 text-xs text-ink-3"><summary className="cursor-pointer">Storage</summary><div className="mt-3 space-y-3">{node.vitals.disks.map((disk, index) => <Meter key={index} label={`Volume ${index + 1}`} used={disk.used} total={disk.total} />)}</div></details>}
        {Object.entries(node.errors).map(([kind, message]) => <p key={kind} role="status" className="mt-3 text-xs text-danger">{message}</p>)}
        {showEngineControls(snapshot, node) && <section className="mt-4 border-t border-line pt-3" aria-label={`Engines on ${node.name}`}><h3 className="mb-2 text-xs font-medium text-ink">Engines</h3>
          {!hasEngineGrant(node) ? <p className="text-xs text-ink-3">Engine control was not granted. Pair again on this node to enable it.</p>
            : node.engines == null ? !node.errors.engines && !node.errors.inventory && <p role="status" className="text-xs text-ink-3">Reading engine inventory…</p>
            : node.engines.length === 0 ? <p className="text-xs text-ink-3">No registered engines.</p> : node.engines.map((engine) => <div key={engine.id} className="flex flex-wrap items-center gap-2 border-b border-line-soft py-2 last:border-0">
              <div className="min-w-0 flex-1"><p className="truncate text-xs text-ink">{engine.name}</p><p className="text-[10px] text-ink-3">{engine.busy ? 'Serving active work' : engine.ready ? 'Ready' : engine.running ? 'Starting' : 'Stopped'}{engine.ownership === 'external' ? ' · externally managed' : ''}</p></div>
              {engine.running
                ? <>
                  <button type="button" className={button} disabled={busy || !canChangeEngine(snapshot, node, engine, 'restart', canInterruptEngine(node, engine))} onClick={() => setConfirm({ node, engine, operation: 'restart' })}><RotateCcw size={12} />Restart</button>
                  <button type="button" className={button} disabled={busy || !canChangeEngine(snapshot, node, engine, 'stop', canInterruptEngine(node, engine))} onClick={() => setConfirm({ node, engine, operation: 'stop' })}><Square size={12} />Stop</button>
                </>
                : <button type="button" className={button} disabled={busy || !canChangeEngine(snapshot, node, engine, 'start')} onClick={() => void action(node.key, engine.id, 'start')}><Play size={12} />Start</button>}
            </div>)}
        </section>}
        {!!node.report?.checkpoints.length && <details className="mt-3 text-xs text-ink-3"><summary className="cursor-pointer">Prepared checkpoints · {node.report.checkpoints.length}</summary><ul className="mt-2 space-y-1">{node.report.checkpoints.map((checkpoint) => <li key={checkpoint.id} className="flex justify-between gap-2"><span className="truncate">{checkpoint.name}</span><span>{bytes(checkpoint.bytes)}</span></li>)}</ul></details>}
        {(node.vitals || node.report || node.updatedAt > 0) && <p className="mt-3 text-[10px] text-ink-3">Updated {new Date(node.vitals?.observedAt ?? node.report?.observedAt ?? node.updatedAt).toLocaleTimeString()}</p>}
      </article>)}</div>
      {snapshot?.nodes.length === 1 && <p className="text-sm text-ink-3">{engineControlsAvailable ? 'Pair another computer to manage it here.' : 'Pair another computer to see its capacity here.'}</p>}
      {!!snapshot?.actions.length && <details className="rounded-lg border border-line p-4 text-xs text-ink-2"><summary className="cursor-pointer">Actions this session</summary><ul className="mt-3 space-y-2">{snapshot.actions.map((entry, index) => <li key={index}>{new Date(entry.at).toLocaleTimeString()} · {entry.node} · {entry.action} {entry.serverId} · {entry.outcome}{entry.forced ? ' · interruption allowed' : ''}</li>)}</ul></details>}
    </div></div>
    {confirm && <ConfirmDialog title={`${confirm.operation === 'restart' ? 'Restart' : 'Stop'} ${confirm.engine.name}?`}
      message={`${confirm.node.name}: ${confirm.engine.busy ? 'This will interrupt active work on this engine.' : 'The engine will be unavailable while this action runs.'}`}
      confirmLabel={confirm.engine.busy ? `Interrupt and ${confirm.operation}` : confirm.operation === 'restart' ? 'Restart engine' : 'Stop engine'}
      tone={confirm.engine.busy ? 'danger' : 'default'}
      onCancel={() => setConfirm(null)} onConfirm={() => void action(confirm.node.key, confirm.engine.id, confirm.operation, confirm.engine.busy)} />}

  </div>;
}
