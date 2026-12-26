import { useEffect, useRef, useState, type MouseEvent } from 'react';
import type {
  DriveReading,
  ImpulseAction,
  ImpulseBeatPreview,
  ImpulseManualBeat,
  ImpulseLoopState,
  ImpulseSchedule,
  ImpulseSettings,
  ProviderConfig,
  SavedImpulseDecision,
} from '../../types';

/**
 * The impulse loop's controls, and the only honest view of what it has been doing.
 *
 * Three switches rather than one, in ascending order of what they cost to be wrong about: run at
 * all, queue work, interrupt me. They are separate controls because they are separate decisions,
 * and because a person turning this on for the first time should be able to find out whether its
 * judgement is worth anything before it is given a way to act on it.
 *
 * Below them is the journal. That is the actual deliverable of the feature: the entries where a
 * model was consulted and the answer was "do nothing" are the only evidence that the gate has
 * judgement rather than a coin, so they are shown as prominently as the ones where it acted.
 */

const DRIVE_LABEL: Record<DriveReading['id'], string> = {
  vigilance: 'Vigilance',
  curiosity: 'Curiosity',
  diligence: 'Diligence',
  company: 'Company',
  rest: 'Rest',
};

const ACTION_STYLE: Record<ImpulseAction, string> = {
  sleep: 'text-ink-3',
  note: 'text-ink-2',
  act: 'text-accent',
  speak: 'text-warning',
};

const ago = (at: number, now: number): string => {
  const minutes = Math.round((now - at) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  return hours < 24 ? `${hours}h ago` : `${Math.round(hours / 24)}d ago`;
};

function Switch({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  disabled?: boolean;
  onChange(next: boolean): void;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-2 py-1">
      <input
        type="checkbox"
        className="mt-0.5"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        <span className="text-xs text-ink">{label}</span>
        <span className="block text-[11px] leading-4 text-ink-3">{hint}</span>
      </span>
    </label>
  );
}

function Drives({ drives }: { drives: DriveReading[] }) {
  return (
    <div className="mt-3 grid grid-cols-5 gap-2">
      {drives.map((drive) => (
        <div key={drive.id}>
          <div className="flex h-16 w-full items-end overflow-hidden rounded bg-surface-2" title={`${drive.level.toFixed(2)}`}>
            <div
              className={`w-full rounded-b ${drive.id === 'rest' ? 'bg-ink-3' : 'bg-accent'}`}
              // The bar grows from the bottom, so a glance reads as five levels rather than
              // five numbers. `rest` is the odd one out in colour because it subtracts.
              style={{ height: `${Math.round(Math.min(1, Math.max(0, drive.level)) * 100)}%` }}
            />
          </div>
          <div className="mt-1 text-[10px] leading-3 text-ink-3">{DRIVE_LABEL[drive.id]}</div>
        </div>
      ))}
    </div>
  );
}

function PreviewBeat({ disabled }: { disabled: boolean }) {
  const [result, setResult] = useState<ImpulseBeatPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function preview() {
    setBusy(true);
    setResult(null);
    setError('');
    try {
      setResult(await window.electronAPI.impulse.previewBeat());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not preview this beat.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 border-t border-edge pt-3">
      <div className="flex items-center justify-between gap-2 text-[11px] text-ink-3">
        <span>Gate preview</span>
        <button type="button" onClick={() => void preview()} disabled={busy || disabled}
          className="rounded border border-edge px-2 py-0.5 text-[11px] text-ink-2 hover:bg-surface-2 disabled:opacity-50">
          {busy ? 'Previewing…' : 'Preview beat'}
        </button>
      </div>
      <p className="mt-1 text-[11px] text-ink-3">Uses a recent Vitals reading and starts with empty drives. The preview stops at the gate.</p>
      {error && <p role="status" className="mt-2 text-[11px] text-ink-2">{error}</p>}
      {result && (
        <div role="status">
          <Drives drives={result.drives} />
          <p className="mt-2 text-[11px] text-ink-2">
            {result.deliberate ? 'Would request deliberation.' : 'Would skip deliberation.'} {result.reason}
          </p>
        </div>
      )}
    </div>
  );
}

const scheduleLabels: Record<ImpulseSchedule['phase'], string> = {
  off: '',
  waiting: 'Waiting for the next idle beat.',
  paused: 'Paused for foreground activity.',
  thinking: 'Waiting for the selected local model.',
  quiet: 'The gate skipped the model.',
  recorded: 'Saved one Impulse decision.',
  retry: 'The next beat will wait longer.',
};

function ScheduledBeats({ canStart }: { canStart: boolean }) {
  const [schedule, setSchedule] = useState<ImpulseSchedule | null>(null);
  const [notifications, setNotifications] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const request = useRef(0);

  useEffect(() => {
    const refresh = () => {
      const version = ++request.current;
      const api = window.electronAPI.impulse;
      void Promise.all([api.schedule(), api.notifications()]).then(([current, allowed]) => {
        if (request.current !== version) return;
        setSchedule(current);
        setNotifications(allowed);
      }).catch(() => {});
    };
    if (busy) return;
    refresh();
    const timer = window.setInterval(refresh, 3_000);
    return () => {
      window.clearInterval(timer);
      request.current += 1;
    };
  }, [busy, canStart]);

  async function toggle(event: MouseEvent<HTMLButtonElement>, notification = false) {
    if (!event.isTrusted || busy || !schedule) return;
    request.current += 1;
    setError('');
    setBusy(true);
    try {
      const api = window.electronAPI.impulse;
      if (notification) setNotifications(await api.setNotifications(!notifications));
      else setSchedule(await api.setSchedule(!schedule.enabled));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not update the Impulse schedule.');
    } finally {
      setBusy(false);
    }
  }

  const status = schedule && (schedule.reason || scheduleLabels[schedule.phase]);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-3">
      <button type="button" onClick={(event) => void toggle(event)} disabled={busy || !schedule || (!canStart && !schedule.enabled)}
        className="rounded border border-edge px-2 py-0.5 text-ink-2 hover:bg-surface-2 disabled:opacity-50">
        {schedule?.enabled ? 'Stop scheduled beats' : 'Start scheduled beats'}
      </button>
      <span>Runs when Antimatter is idle, including while it is in the tray.</span>
      {schedule?.enabled && (
        <button type="button" aria-pressed={notifications} onClick={(event) => void toggle(event, true)} disabled={busy}
          className="rounded border border-edge px-2 py-0.5 text-ink-2 hover:bg-surface-2 disabled:opacity-50">
          {notifications ? 'Mute Impulse notifications' : 'Allow Impulse notifications'}
        </button>
      )}
      {(error || status) && <p role="status" className="basis-full">{error || status}</p>}
    </div>
  );
}

function ManualBeat({
  value, onChange, disabled, modelReady, onSaved,
}: {
  value: ImpulseSettings;
  onChange(next: ImpulseSettings): void;
  disabled: boolean;
  modelReady: boolean;
  onSaved(): void;
}) {
  const [sources, setSources] = useState<ProviderConfig[]>([]);
  const [result, setResult] = useState<ImpulseManualBeat | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const mounted = useRef(false);
  const source = sources.find((entry) => entry.id === value.gateProvider);
  const models = source?.models.filter((model) => !model.hidden) ?? [];
  const model = models.find((entry) => entry.id === value.gateModel);

  useEffect(() => {
    mounted.current = true;
    const load = async () => {
      try {
        const available = await window.electronAPI.providers.list();
        if (mounted.current) setSources(available.filter((entry) =>
          entry.baseUrl.startsWith('http://127.0.0.1:') && (!entry.protocol || entry.protocol === 'openai-chat') && !entry.credentialConfigured));
      } catch {
        if (mounted.current) setSources([]);
      }
    };
    void load();
    return () => { mounted.current = false; };
  }, []);

  async function run(event: MouseEvent<HTMLButtonElement>) {
    if (!event.isTrusted || busy) return;
    setResult(null);
    setError('');
    setBusy(true);
    try {
      const api = window.electronAPI.impulse;
      let current = await api.runBeat();
      while (mounted.current && current.phase === 'pending') {
        setResult(current);
        await new Promise<void>((resolve) => window.setTimeout(resolve, 250));
        if (mounted.current) current = await api.pollBeat(current.id);
      }
      if (!mounted.current) return;
      setResult(current);
      if (current.decisionId) onSaved();
    } catch (cause) {
      if (mounted.current) setError(cause instanceof Error ? cause.message : 'Could not run the beat.');
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const controlClass = 'ml-2 w-40 rounded border border-edge bg-surface-2 px-1 py-0.5 text-xs text-ink';
  return (
    <div className="mt-3 border-t border-edge pt-3">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-[11px] text-ink-3">
          Gate source
          <select value={source?.id ?? ''} disabled={busy || disabled}
            onChange={(event) => onChange({ ...value, gateProvider: event.target.value || null, gateModel: null })}
            className={controlClass}>
            <option value="">Select a local source</option>
            {sources.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select>
        </label>
        <label className="text-[11px] text-ink-3">
          Gate model
          <select value={model?.id ?? ''} disabled={busy || disabled || !source}
            onChange={(event) => onChange({ ...value, gateModel: event.target.value || null })}
            className={controlClass}>
            <option value="">Select a model</option>
            {models.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select>
        </label>
        <button type="button" disabled={busy || disabled || !modelReady || !model} onClick={(event) => void run(event)}
          className="rounded border border-edge px-2 py-0.5 text-[11px] text-ink-2 hover:bg-surface-2 disabled:opacity-50">
          {busy ? 'Thinking…' : 'Beat now'}
        </button>
      </div>
      {(error || result) && <p role="status" className="mt-2 text-[11px] text-ink-2">{error || result?.reason}</p>}
      <ScheduledBeats canStart={!disabled && modelReady && Boolean(model)} />
    </div>
  );
}

export function ImpulsePanel({
  value,
  onChange,
  disabled,
  previewEnabled,
  modelReady,
  decisionId,
}: {
  value: ImpulseSettings;
  onChange(next: ImpulseSettings): void;
  disabled?: boolean;
  previewEnabled: boolean;
  modelReady: boolean;
  decisionId?: string;
}) {
  const [state, setState] = useState<ImpulseLoopState | null>(null);
  const [entries, setEntries] = useState<SavedImpulseDecision[] | null>(null);
  const [readingJournal, setReadingJournal] = useState(false);
  const history = useRef<HTMLDivElement>(null);
  const [counters, setCounters] = useState<{ quietTicks: number; overflowed: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const now = Date.now();
  const available = state !== null && state.available !== false;

  const refresh = () => {
    const api = window.electronAPI.impulse;
    if (!api) return;
    void api.state().then(setState).catch(() => setState(null));
    void api.counters().then(setCounters).catch(() => setCounters(null));
  };

  useEffect(() => {
    refresh();
    if (state?.available === false) return;
    const timer = window.setInterval(refresh, 5_000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.enabled, state?.available]);

  useEffect(() => {
    if (!decisionId) {
      setReadingJournal(false);
      return;
    }
    let current = true;
    setEntries(null);
    setReadingJournal(true);
    void window.electronAPI.impulse.decision(decisionId)
      .then((entry) => { if (current) setEntries(entry ? [entry] : []); })
      .catch(() => { if (current) setEntries([]); })
      .finally(() => { if (current) setReadingJournal(false); });
    return () => { current = false; };
  }, [decisionId]);

  useEffect(() => {
    if (!decisionId || disabled || readingJournal || entries === null) return;
    const frame = window.requestAnimationFrame(() => history.current?.scrollIntoView({ block: 'end' }));
    return () => window.cancelAnimationFrame(frame);
  }, [decisionId, disabled, entries, readingJournal]);

  const beat = () => {
    setBusy(true);
    void window.electronAPI.impulse
      ?.tick()
      .catch(() => undefined)
      .finally(() => {
        setBusy(false);
        refresh();
      });
  };

  async function reviewJournal() {
    setReadingJournal(true);
    try {
      setEntries(await window.electronAPI.impulse.journal(25));
    } catch {
      setEntries([]);
    } finally {
      setReadingJournal(false);
    }
  }

  return (
    <div className="rounded border border-edge bg-surface p-3">
      <Switch
        label="Run the impulse loop"
        hint={available
          ? 'A heartbeat that senses this machine and decides whether anything is worth doing. On its own it can only write in its journal.'
          : 'Allows manual previews, one-shot beats, and scheduling.'}
        checked={value.enabled}
        disabled={disabled}
        onChange={(enabled) => onChange({ ...value, enabled })}
      />
      <Switch
        label="May queue work"
        hint={
          !available ? 'Saved preference for future agent dispatch.' : value.actAgentId
            ? `Hands bounded jobs to the "${value.actAgentId}" agent, up to ${value.budget.actsPerHour} an hour.`
            : 'Nominate an agent below first — without one, work is refused and recorded as a note.'
        }
        checked={value.mayAct}
        disabled={disabled || !value.enabled}
        onChange={(mayAct) => onChange({ ...value, mayAct })}
      />
      {available && (
        <Switch
          label="May interrupt me"
          hint={`Sends a desktop notification when it judges you would want one, up to ${value.budget.speechPerHour} an hour.`}
          checked={value.maySpeak}
          disabled={disabled || !value.enabled}
          onChange={(maySpeak) => onChange({ ...value, maySpeak })}
        />
      )}

      <div className="mt-3 flex flex-wrap items-end gap-3 border-t border-edge pt-3">
        <label className="text-[11px] text-ink-3">
          Heartbeat
          <input
            type="number"
            min={15}
            max={3600}
            value={value.tickSeconds}
            disabled={disabled || !value.enabled}
            onChange={(event) => onChange({ ...value, tickSeconds: Number(event.target.value) || 60 })}
            className="ml-2 w-20 rounded border border-edge bg-surface-2 px-1 py-0.5 text-xs text-ink"
          />
          <span className="ml-1">s</span>
        </label>
        <label className="text-[11px] text-ink-3">
          Thoughts/hour
          <input
            type="number"
            min={0}
            max={240}
            value={value.budget.deliberationsPerHour}
            disabled={disabled || !value.enabled}
            onChange={(event) =>
              onChange({
                ...value,
                budget: { ...value.budget, deliberationsPerHour: Number(event.target.value) || 0 },
              })
            }
            className="ml-2 w-20 rounded border border-edge bg-surface-2 px-1 py-0.5 text-xs text-ink"
          />
        </label>
        <label className="text-[11px] text-ink-3">
          Agent for its work
          <input
            type="text"
            placeholder="none"
            value={value.actAgentId ?? ''}
            disabled={disabled || !value.enabled}
            onChange={(event) => onChange({ ...value, actAgentId: event.target.value.trim() || null })}
            className="ml-2 w-40 rounded border border-edge bg-surface-2 px-1 py-0.5 text-xs text-ink"
          />
        </label>
      </div>

      {value.enabled && !available && <PreviewBeat disabled={Boolean(disabled) || !previewEnabled} />}
      {value.enabled && !available && (
        <ManualBeat value={value} onChange={onChange} disabled={Boolean(disabled)}
          modelReady={modelReady} onSaved={() => void reviewJournal()} />
      )}
      {value.enabled && state && available && (
        <div className="mt-3 border-t border-edge pt-3">
          <div className="flex items-center justify-between text-[11px] text-ink-3">
            <span>
              {state.running ? 'Awake' : 'Idle'}
              {state.lastTickAt ? ` · last beat ${ago(state.lastTickAt, now)}` : ''}
              {` · ${state.spend.deliberations}/${value.budget.deliberationsPerHour} thoughts this hour`}
              {counters ? ` · ${counters.quietTicks} quiet beats` : ''}
            </span>
            <button
              type="button"
              onClick={beat}
              disabled={busy}
              className="rounded border border-edge px-2 py-0.5 text-[11px] text-ink-2 hover:bg-surface-2 disabled:opacity-50"
            >
              {busy ? 'Thinking…' : 'Beat now'}
            </button>
          </div>

          {state.drives.length > 0 && <Drives drives={state.drives} />}

          {/* Why the last beat did not reach a model, which on an idle machine is every beat. */}
          {state.lastGate && <p className="mt-2 text-[11px] text-ink-3">Gate: {state.lastGate}</p>}
          {state.error && <p className="mt-1 text-[11px] text-danger">{state.error}</p>}

          {state.pending.length > 0 && (
            <div className="mt-2">
              <div className="text-[11px] font-medium text-ink-2">On the bus</div>
              {state.pending.map((row) => (
                <div key={row.key} className="text-[11px] text-ink-3">
                  {row.summary} <span className="opacity-60">({row.key})</span>
                </div>
              ))}
            </div>
          )}

          {state.workingSet.length > 0 && (
            <div className="mt-2">
              <div className="text-[11px] font-medium text-ink-2">Carrying</div>
              {state.workingSet.map((concern) => (
                <div key={concern.id} className="text-[11px] text-ink-3">
                  {concern.text} <span className="opacity-60">· seen {concern.visits}×</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      <div ref={history} className="mt-3 border-t border-edge pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="text-[11px] font-medium text-ink-2">Decisions</div>
          <button
            type="button"
            onClick={() => void reviewJournal()}
            disabled={readingJournal}
            className="rounded border border-edge px-2 py-0.5 text-[11px] text-ink-2 hover:bg-surface-2 disabled:opacity-50"
          >
            {readingJournal ? 'Reading saved decisions…' : entries === null ? 'Show saved decisions' : 'Reload saved decisions'}
          </button>
        </div>
        {entries?.length === 0 && (
          <p className="mt-1 text-[11px] text-ink-3">No compatible saved decisions in this profile.</p>
        )}
        {entries && entries.length > 0 && (
          <ul className="mt-1 space-y-1">
            {entries.map((entry) => (
              <li key={entry.id} className="break-words text-[11px] leading-4">
                <span className="text-ink-3">{ago(entry.at, now)}</span>{' '}
                <span className={ACTION_STYLE[entry.action]}>{entry.action}</span>
                {entry.intended && entry.intended !== entry.action && (
                  <span className="text-ink-3"> (wanted to {entry.intended})</span>
                )}
                <span className="text-ink-2"> — {entry.reason}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
