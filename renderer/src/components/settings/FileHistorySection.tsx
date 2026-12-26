import { useEffect, useState } from 'react';
import { announceDeveloperSettings } from '../../lib/developerSettingsChanged';
import type { FileHistorySettings } from '../../types';
import { FileHistoryPanel } from '../developer/FileHistoryPanel';

export function FileHistorySection() {
  const [value, setValue] = useState<FileHistorySettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.fileHistory
      .settings()
      .then((stored) => {
        if (!cancelled) setValue(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read the file history setting:', cause);
        setError('Could not read this setting. It is unchanged.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = (next: FileHistorySettings) => {
    const previous = value;
    setValue(next);
    setError('');
    setSaving(true);
    void window.electronAPI.fileHistory
      .setEnabled(next.enabled)
      .then((stored) => {
        setValue(stored);
        announceDeveloperSettings();
      })
      .catch((cause) => {
        console.error('Could not save the file history setting:', cause);
        setValue(previous);
        setError('Could not save the fileHistory setting.');
      })
      .finally(() => setSaving(false));
  };

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">File history</h3>
      <FileHistoryPanel value={value ?? { enabled: false }} onChange={apply} disabled={!value || saving} />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
