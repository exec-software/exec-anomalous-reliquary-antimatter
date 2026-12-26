import { useEffect, useState } from 'react';
import type { MachineWideSettings } from '../../types';
import { MachineWidePanel } from '../developer/MachineWidePanel';

const FALLBACK: MachineWideSettings = { withoutAsking: false };

export function MachineWideSection() {
  const [value, setValue] = useState<MachineWideSettings | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.developer
      .getMachineWide()
      .then((stored) => {
        if (!cancelled) setValue(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read the machine-wide command setting:', cause);
        setError('Could not read this setting. It is unchanged.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = async (next: MachineWideSettings) => {
    setSaving(true);
    setError('');
    try { setValue(await window.electronAPI.developer.setMachineWide(next)); }
    catch { setError('Could not save the machine-wide command preference.'); }
    finally { setSaving(false); }
  };

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Commands that change the machine</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        Full access is permission over the project. A command that reaches past it — installing a system package,
        running something as root — is put to you anyway, unless you answer here in advance.
      </p>
      <MachineWidePanel value={value ?? FALLBACK} onChange={(next) => void apply(next)} disabled={!value || saving} />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
