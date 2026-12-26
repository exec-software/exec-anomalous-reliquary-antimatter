import { useEffect, useState } from 'react';
import type { ScreenCaptureSettings } from '../../types';
import { ScreenCapturePanel } from '../developer/ScreenCapturePanel';

export function ScreenCaptureSection() {
  const [available, setAvailable] = useState<{ named: boolean; window: boolean; screen: boolean } | null>(null);
  const [setting, setSetting] = useState<ScreenCaptureSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let disposed = false;
    const api = window.electronAPI.developer;
    void api.getScreenCapture().then((stored) => {
      if (!disposed) setSetting(stored);
    }).catch(() => {
      if (!disposed) setError('Could not read the screen capture preference.');
    });
    const update = () => {
      void Promise.all([
        api.namedScreenshotAvailable().catch(() => false),
        api.windowScreenshotAvailable().catch(() => false),
        api.screenScreenshotAvailable().catch(() => false),
      ]).then(([named, window, screen]) => {
        if (!disposed) setAvailable({ named, window, screen });
      });
    };
    update();
    const timer = window.setInterval(update, 2500);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, []);

  const apply = async (withoutAsking: boolean) => {
    setSaving(true);
    setError('');
    try {
      setSetting(await window.electronAPI.developer.setScreenCapture({ withoutAsking }));
    } catch {
      setError('Could not save the screen capture preference.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Screen capture</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">What a model may photograph and when you are asked.</p>
      <ScreenCapturePanel
        available={available}
        withoutAsking={setting?.withoutAsking ?? false}
        disabled={!setting || saving}
        onChange={(enabled) => void apply(enabled)}
      />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
