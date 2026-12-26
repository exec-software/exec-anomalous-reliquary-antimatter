import { useEffect, useState } from 'react';
import { SlidersHorizontal, X } from 'lucide-react';
import type { AutoContinueSettings } from '../../types';
import { AutoContinuePanel } from './AutoContinuePanel';
import { ModelTestPromptsPanel } from './ModelTestPromptsPanel';
import { PluginToolbar } from '../../plugins/actionSurfaces';

const DEFAULT_CONTINUATION: AutoContinueSettings = { enabled: false, maxContinues: 3, onRoundLimit: true };

interface Props {
  onClose: () => void;
}

/**
 * Developer: the switches that change how Antimatter runs a turn.
 *
 * Its own page rather than a section of Settings, because the two answer different questions.
 * Settings is where sources, models, connections and updates are configured — the things that
 * decide *what* answers. This is where the behaviour around whatever is answering is changed,
 * and those are the settings worth being able to find quickly and turn off again.
 */
export function DeveloperPage({ onClose }: Props) {
  const [settings, setSettings] = useState<AutoContinueSettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.developer
      .getAutoContinue()
      .then((stored) => {
        if (!cancelled) setSettings(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read developer settings:', cause);
        setError('Could not read these settings. They are unchanged.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = async (next: AutoContinueSettings) => {
    setError('');
    setSaving(true);
    try { setSettings(await window.electronAPI.developer.setAutoContinue(next)); }
    catch { setError('Could not save Chat continuation settings.'); }
    finally { setSaving(false); }
  };

  return (
    <div className="absolute inset-0 overflow-y-auto bg-surface">
      <header className="sticky top-0 z-10 flex items-center gap-2 border-b border-line bg-surface-2 px-4 py-2.5">
        <SlidersHorizontal size={16} className="text-primary" />
        <h1 className="text-sm font-semibold text-ink">Developer</h1>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-[11px] text-ink-2 transition hover:border-primary/60 hover:text-ink"
        >
          <X size={12} />
          Done
        </button>
      </header>

      <div className="mx-auto w-full max-w-3xl px-4 py-5">
        {error && (
          <p role="alert" className="mb-4 rounded-md border border-danger/50 bg-danger/5 px-3 py-2 text-xs text-danger">
            {error}
          </p>
        )}

        <section>
          <h2 className="text-xs font-medium uppercase tracking-wide text-ink-3">Turns</h2>
          <p className="mt-1 text-xs text-ink-2">
            How far Antimatter goes on its own once you have sent a message. These apply to turns you start in the desktop Chat.
          </p>
          <div className="mt-3">
            <AutoContinuePanel
              value={settings ?? DEFAULT_CONTINUATION}
              onChange={(value) => void apply(value)}
              disabled={!settings || saving}
            />
          </div>
        </section>

        <PluginToolbar location="developer" />
        <ModelTestPromptsPanel />
      </div>
    </div>
  );
}
