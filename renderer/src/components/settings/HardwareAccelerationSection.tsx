import { useEffect, useState } from 'react';
import type { HardwareAccelerationSettings } from '../../types';
import { HardwareAccelerationPanel } from '../developer/HardwareAccelerationPanel';

const FALLBACK: HardwareAccelerationSettings = { enabled: true };

export function HardwareAccelerationSection() {
  const [value, setValue] = useState<HardwareAccelerationSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.graphics
      .settings()
      .then((stored) => {
        if (!cancelled) setValue(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        setError(cause instanceof Error ? cause.message : 'Could not read the graphics setting.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = async (next: HardwareAccelerationSettings) => {
    setSaving(true);
    setError('');
    try {
      setValue(await window.electronAPI.graphics.setEnabled(next.enabled));
    } catch (cause) {
      console.error('Could not save the GPU setting:', cause);
      setError('Could not save the graphics setting.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Graphics</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        Whether Antimatter&rsquo;s own window and the preview pane are drawn with the GPU. This is also what decides
        whether a WebGL page can run inside the preview at all.
      </p>
      <HardwareAccelerationPanel value={value ?? FALLBACK} onChange={apply} disabled={!value || saving} />
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
