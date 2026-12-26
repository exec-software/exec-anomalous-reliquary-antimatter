import { useEffect, useRef, useState } from 'react';
import type { ImpulseSettings } from '../../types';
import { ImpulsePanel } from '../developer/ImpulsePanel';

const FALLBACK: ImpulseSettings = {
  enabled: false,
  tickSeconds: 60,
  gateProvider: null,
  gateModel: null,
  budget: { deliberationsPerHour: 20, actsPerHour: 4, speechPerHour: 2 },
  mayAct: false,
  maySpeak: false,
  actAgentId: null,
};

export function ImpulseSection({ decisionId }: { decisionId?: string }) {
  const [value, setValue] = useState<ImpulseSettings | null>(null);
  const [error, setError] = useState('');
  const lastSaved = useRef<ImpulseSettings | null>(null);
  const pending = useRef(Promise.resolve());
  const changes = useRef(0);

  useEffect(() => {
    let cancelled = false;
    window.electronAPI.impulse
      .settings()
      .then((stored) => {
        if (cancelled) return;
        lastSaved.current = stored;
        setValue(stored);
      })
      .catch((cause) => {
        if (cancelled) return;
        console.error('Could not read Impulse preferences:', cause);
        setError('Could not read Impulse preferences.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const apply = (next: ImpulseSettings) => {
    const change = ++changes.current;
    setValue(next);
    setError('');
    pending.current = pending.current
      .then(() => window.electronAPI.impulse.setSettings(next))
      .then((stored) => {
        lastSaved.current = stored;
        if (change === changes.current) setValue(stored);
      })
      .catch((cause) => {
        console.error('Could not save Impulse preferences:', cause);
        if (change !== changes.current) return;
        setValue(lastSaved.current);
        setError('Could not save Impulse preferences.');
      });
  };

  return (
    <section id="settings-detail-impulse" className="mb-6">
      <h3 className="text-sm font-medium text-ink">Impulse loop</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        Preview the gate, run one beat, or schedule beats with a selected local model. Decisions are saved in this profile’s journal.
      </p>
      <ImpulsePanel value={value ?? FALLBACK} onChange={apply} disabled={!value}
        decisionId={decisionId} previewEnabled={lastSaved.current?.enabled === true}
        modelReady={lastSaved.current?.enabled === true && lastSaved.current === value} />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
    </section>
  );
}
