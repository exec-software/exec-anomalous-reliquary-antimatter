import { useEffect, useState } from 'react';
import { announceDeveloperSettings } from '../../lib/developerSettingsChanged';
import type { WhiteboardSettings } from '../../types';
import { WhiteboardPanel } from '../developer/WhiteboardPanel';

export function WhiteboardSection() {
  const [value, setValue] = useState<WhiteboardSettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.whiteboard
      .settings()
      .then((stored) => {
        if (!cancelled) setValue(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read the whiteboard setting:', cause);
        setError('Could not read this setting. It is unchanged.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = (next: WhiteboardSettings) => {
    const previous = value;
    setValue(next);
    setError('');
    setSaving(true);
    void window.electronAPI.whiteboard
      .setEnabled(next.enabled)
      .then((stored) => {
        setValue(stored);
        announceDeveloperSettings();
      })
      .catch((cause) => {
        console.error('Could not save the whiteboard setting:', cause);
        setValue(previous);
        setError('Could not save the whiteboard setting.');
      })
      .finally(() => setSaving(false));
  };

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Whiteboard</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        A planning surface for each conversation.
      </p>
      <WhiteboardPanel value={value ?? { enabled: false }} onChange={apply} disabled={!value || saving} />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
