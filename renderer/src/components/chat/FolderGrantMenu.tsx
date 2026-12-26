import { useEffect, useRef, useState } from 'react';
import { FolderPlus, Globe, Plus, ShieldOff, X } from 'lucide-react';
import type { ToolGrantsState } from '../../types';
import { ConfirmDialog } from '../ConfirmDialog';

const folderName = (path: string): string => path.split(/[\\/]/).filter(Boolean).pop() ?? path;

export function FolderGrantMenu() {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<ToolGrantsState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmOutside, setConfirmOutside] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const api = typeof window === 'undefined' ? undefined : window.electronAPI?.toolGrants;

  useEffect(() => {
    if (!api) return;
    let live = true;
    const refresh = () => { void api.state().then((next) => { if (live) setState(next); }).catch(() => {}); };
    refresh();
    const stop = api.onChanged(refresh);
    return () => { live = false; stop?.(); };
  }, [api]);

  useEffect(() => {
    if (!open) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('pointerdown', closeOnOutsidePointer);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePointer);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [open]);

  if (!api) return null;

  const run = async (action: () => Promise<ToolGrantsState | null>) => {
    setBusy(true);
    setError('');
    try {
      const next = await action();
      if (next) setState(next);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const roots = state?.roots ?? [];
  const outside = state?.outsideEnabled === true;
  const count = roots.length;
  const label = outside ? 'Other folders' : count === 0 ? 'Folders' : count === 1 ? folderName(roots[0].path) : `${count} folders`;

  return (
    <div ref={rootRef} className="relative min-w-0">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label="Folders tools may use outside the project"
        title={
          outside ? 'Chat tools can use other local folders for this session.'
          : count === 0
            ? 'Tools work inside the project only. Allow another folder for this session.'
            : `Also allowed this session:\n${roots.map((root) => root.path).join('\n')}`
        }
        className={`flex h-8 min-w-0 max-w-[180px] items-center gap-1.5 rounded-lg px-2 text-xs transition hover:bg-surface-2 hover:text-ink ${
          open ? 'bg-surface-2 text-ink' : outside || count > 0 ? 'text-ink' : 'text-ink-2'
        }`}
      >
        {outside ? <ShieldOff size={15} className="shrink-0 text-danger" />
          : <FolderPlus size={15} className={`shrink-0 ${count > 0 ? 'text-primary' : 'text-ink-3'}`} />}
        <span className="truncate [@container_composer-thinking-tools_(max-width:400px)]:sr-only">{label}</span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Folders outside the project"
          className="absolute bottom-full left-0 z-20 mb-2 w-80 rounded-xl border border-line bg-surface-2 p-3 shadow-xl shadow-black/40"
        >
          <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-ink-3">Allowed this session</p>
          <p className="mb-2 text-[11px] leading-snug text-ink-3">
            Add a folder for Chat tools and delegated Agents. Access lasts until Antimatter closes.
          </p>

          <div className="mt-3 border-t border-line pt-2.5">
            <label className="flex cursor-pointer items-start gap-2">
              <input
                type="checkbox"
                checked={outside}
                disabled={busy}
                onChange={(event) => {
                  if (event.target.checked) setConfirmOutside(true);
                  else void run(() => api.setOutsideEnabled(false));
                }}
                className="mt-0.5 shrink-0 accent-danger"
              />
              <span className="min-w-0">
                <span className="flex items-center gap-1.5 text-xs text-ink">
                  <Globe size={13} className="shrink-0 text-danger" />
                  Allow other local folders
                </span>
                <span className="mt-0.5 block text-[11px] leading-snug text-ink-3">
                  Chat can use other folders for file tools, Git inspection, and command working directories until you turn this off or Antimatter closes.
                </span>
              </span>
            </label>
          </div>
          {roots.length > 0 && (
            <ul className="mb-2 space-y-1">
              {roots.map((root) => (
                <li key={root.path} className="flex items-center gap-2 rounded-lg border border-line bg-surface-3 px-2.5 py-1.5">
                  <FolderPlus size={13} className="shrink-0 text-primary" />
                  <span className="min-w-0 flex-1 truncate text-xs text-ink" title={root.reason ? `${root.path}\n${root.reason}` : root.path}>
                    {root.path}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void run(() => api.revoke(root.path))}
                    aria-label={`Stop allowing ${root.path}`}
                    className="shrink-0 rounded p-0.5 text-ink-3 transition hover:bg-surface-2 hover:text-danger"
                  >
                    <X size={13} />
                  </button>
                </li>
              ))}
            </ul>
          )}

          <button
            type="button"
            disabled={busy}
            onClick={() => void run(() => api.choose())}
            className="flex w-full items-center gap-2 rounded-lg border border-line bg-surface-3 px-2.5 py-2 text-left text-xs text-ink transition hover:border-primary/60 disabled:opacity-60"
          >
            <Plus size={14} className="shrink-0 text-primary" />
            <span className="min-w-0 flex-1 truncate">Allow a folder…</span>
          </button>

          {(roots.length > 0 || outside) && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void run(() => api.revokeAll())}
              className="mt-2 w-full rounded-lg px-2.5 py-1.5 text-[11px] text-ink-3 transition hover:bg-surface-3 hover:text-ink"
            >
              Back to the project only
            </button>
          )}

          {error && <p role="alert" className="mt-2 text-[11px] text-danger">{error}</p>}
        </div>
      )}
      {confirmOutside && <ConfirmDialog title="Allow other local folders for this session?"
        message="Chat can read and edit files, inspect Git repositories, and start commands in folders outside your project and selected folders. Antimatter’s private folders cannot be selected. Commands run with your usual permissions."
        confirmLabel="Allow other folders" tone="danger"
        onCancel={() => setConfirmOutside(false)}
        onConfirm={() => { setConfirmOutside(false); void run(() => api.setOutsideEnabled(true)); }} />}
    </div>
  );
}
