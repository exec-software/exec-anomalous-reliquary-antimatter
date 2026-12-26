import { useEffect, useState } from 'react';
import { Waypoints } from 'lucide-react';
import { announceDeveloperSettings } from '../../lib/developerSettingsChanged';
import type { CodeGraphSettings } from '../../types';

const FALLBACK: CodeGraphSettings = { enabled: false };

export function CodeGraphSection() {
  const [value, setValue] = useState<CodeGraphSettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void window.electronAPI.codeGraph.settings().then((stored) => {
      if (!cancelled) setValue(stored);
    }).catch(() => {
      if (!cancelled) setError('Could not read the code graph setting.');
    });
    return () => { cancelled = true; };
  }, []);

  const apply = async (enabled: boolean) => {
    setSaving(true);
    setError('');
    try {
      setValue(await window.electronAPI.codeGraph.setEnabled(enabled));
      announceDeveloperSettings();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not save the code graph setting.');
      // A cleanup failure can occur after the setting has been disabled.
      try { setValue(await window.electronAPI.codeGraph.settings()); } catch { /* Keep the last confirmed state. */ }
    } finally {
      setSaving(false);
    }
  };

  const current = value ?? FALLBACK;

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Code graph</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        Whether the model can ask where a symbol is defined and what reaches it, instead of searching the text of
        every file for its name.
      </p>
      <div className="rounded-lg border border-line bg-surface-2 p-3">
        <label className="flex cursor-pointer items-start gap-2">
          <input
            type="checkbox"
            checked={current.enabled}
            disabled={!value || saving}
            onChange={(event) => void apply(event.target.checked)}
            className="mt-1 accent-[rgb(var(--color-primary))]"
          />
          <span className="min-w-0">
            <span className="flex items-center gap-1.5 text-sm font-medium text-ink">
              <Waypoints size={14} className="text-primary" aria-hidden="true" />
              Index this workspace&rsquo;s code
              <span className="rounded-full bg-warning-bg px-1.5 py-0.5 text-[10px] font-normal text-warning">
                experimental
              </span>
            </span>
            <span className="mt-1 block text-xs leading-relaxed text-ink-2">
              When Chat uses <code>explore_code</code> or <code>code_graph_status</code>, Antimatter
              indexes TypeScript and TSX files in the confirmed workspace. The model can look up a
              definition, its callers, the functions it calls and its importers. Each query checks
              for changes. Large projects may return a partial index.
            </span>
            <span className="mt-1.5 block text-xs leading-relaxed text-ink-3">
              The index in <code>.antimatter/codegraph</code> may take several times the size of
              the source. Turning this off removes Next’s saved indexes from available workspaces.
              Resolution uses names and imports without a type checker.
            </span>
          </span>
        </label>
      </div>
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
