import { ShieldCheck } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { MAX_GUARDRAIL_LIMIT, type GuardrailLimit, type GuardrailSettings } from '../../types';

interface Props {
  legacyDefaults: Omit<GuardrailSettings, 'duplicateReads' | 'turnBudget'>;
  activeLimits: Partial<Record<CountingGuardrailKey, LimitControl>>;
  duplicateReads: boolean | null;
  saving: boolean;
  onDuplicateReadsChange: (enabled: boolean) => void;
}

type CountingGuardrailKey = keyof Props['legacyDefaults'];

interface LimitControl {
  value: GuardrailLimit | null;
  maximum: number;
  save(value: GuardrailLimit): Promise<void>;
}

interface RailCopy {
  key: CountingGuardrailKey;
  title: string;
  /** What the number counts, read after it: "3 replies in a row". */
  unit: string;
  /** The stop reason the carbon records, or null for a rail that retries rather than stops. */
  ends: string | null;
  blurb: ReactNode;
}

/**
 * Every counting rail in the tool loop, in the order a turn meets them.
 *
 * The descriptions say what the rail was written for, not just what it does. A switch whose only
 * label is its own name is a switch nobody dares touch, and the whole point of this page is that
 * the person running a model Antimatter has never met is better placed than Antimatter to say
 * which of these are helping.
 */
const RAILS: RailCopy[] = [
  {
    key: 'repeatedCalls',
    title: 'Repeated calls',
    unit: 'repetitions before pausing',
    ends: 'stalled',
    blurb: (
      <>
        Pause when a tool call repeats with identical arguments or a short sequence of inspections and shell
        commands keeps returning the same results.
      </>
    ),
  },
  {
    key: 'batchOverrun',
    title: 'Oversized batches',
    unit: 'over-cap replies in a row',
    ends: 'flooding',
    blurb: (
      <>
        In desktop Chat, each complete reply can use up to the model&rsquo;s per-reply limit.
        Antimatter lets the model know which calls were accepted. This setting stops the turn if replies keep
        exceeding that limit.
      </>
    ),
  },
  {
    key: 'completionClaims',
    title: 'Hollow completion claims',
    unit: 'claims without productive work',
    ends: 'no-progress',
    blurb: (
      <>
        Replies that say the job is done while only printing a success message or exiting the shell. Rewording the
        echo must not buy another round of the same.
      </>
    ),
  },
  {
    key: 'repeatedValidation',
    title: 'Recycled validation',
    unit: 'claims re-reporting known results',
    ends: 'no-progress',
    blurb: (
      <>
        Completion claims resting on checks already run, with nothing done in between. Repeating a passing test does
        not make the next claim about it true.
      </>
    ),
  },
  {
    key: 'thinkingRetries',
    title: 'Cut off mid-thought',
    unit: 'retries',
    ends: null,
    blurb: (
      <>
        When the output limit cuts a reply off while the model is still deliberating, it is asked for the step
        again rather than the turn ending on half a sentence. Costs a full prompt and reply each time, so it is
        bounded low. Not a stop condition: switching it off ends those turns instead of retrying them.
      </>
    ),
  },
  {
    key: 'thinkingOnlyRetries',
    title: 'Thought without answering',
    unit: 'retries',
    ends: null,
    blurb: (
      <>
        The same courtesy for a reply that was not cut off at all: the model reasoned, then ended its turn with no
        answer and no tool call. Told apart from the one above by the finish reason, because the two look identical
        in a transcript and have different causes.
      </>
    ),
  },
];

const MAX_DESKTOP_TURN_BUDGET = 100_000;

function TurnBudget() {
  const [value, setValue] = useState<GuardrailLimit | null>(null);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let mounted = true;
    void window.electronAPI.chatTurnBudget.get().then((stored) => {
      if (!mounted) return;
      setValue(stored);
      setDraft(String(stored.limit));
    }).catch(() => {
      if (mounted) setError('Could not read the Chat turn budget.');
    });
    return () => { mounted = false; };
  }, []);

  async function save(next: GuardrailLimit) {
    setSaving(true);
    setError('');
    try {
      const stored = await window.electronAPI.chatTurnBudget.set(next);
      setValue(stored);
      setDraft(String(stored.limit));
    } catch {
      setDraft(value ? String(value.limit) : '');
      setError('Could not save the Chat turn budget.');
    } finally {
      setSaving(false);
    }
  }

  function commitLimit() {
    if (!value?.enabled) return;
    const limit = Number(draft);
    if (!Number.isInteger(limit) || limit < 1 || limit > MAX_DESKTOP_TURN_BUDGET) {
      setDraft(String(value.limit));
      setError(`Enter a whole number from 1 to ${MAX_DESKTOP_TURN_BUDGET}.`);
      return;
    }
    setDraft(String(limit));
    if (limit !== value.limit) void save({ enabled: true, limit });
  }

  return (
    <div className="pb-3">
      <label className="flex cursor-pointer items-start gap-2">
        <input type="checkbox" checked={value?.enabled ?? false} disabled={!value || saving}
          className="mt-1 accent-[rgb(var(--color-primary))]"
          onChange={(event) => { if (value) void save({ ...value, enabled: event.target.checked }); }} />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium text-ink">Turn budget</span>
          <span className="mt-1 block text-xs leading-relaxed text-ink-2">
            Sets how many tool calls a desktop Chat turn can make. Auto-continue can add another allowance.
          </span>
        </span>
      </label>
      <div className="mt-2 flex items-center gap-2 pl-6">
        <input type="number" min={1} max={MAX_DESKTOP_TURN_BUDGET} value={draft} disabled={!value?.enabled || saving}
          aria-label="Tool calls per Chat turn" className="w-24 rounded border border-line bg-surface px-2 py-1 text-xs text-ink disabled:opacity-50"
          onChange={(event) => { setDraft(event.target.value); setError(''); }} onBlur={commitLimit}
          onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }} />
        <span className="text-xs text-ink-3">tool calls per turn (1–{MAX_DESKTOP_TURN_BUDGET})</span>
      </div>
      {error && <p role="status" className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}

function Row({
  rail,
  value,
  control,
}: {
  rail: RailCopy;
  value: GuardrailLimit;
  control?: LimitControl;
}) {
  const [draft, setDraft] = useState(String(value.limit));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const maximum = control?.maximum ?? MAX_GUARDRAIL_LIMIT;
  const editable = !!control?.value && !saving;
  useEffect(() => setDraft(String(value.limit)), [value.limit]);

  async function save(next: GuardrailLimit) {
    if (!control) return;
    setSaving(true);
    setError('');
    try {
      await control.save(next);
    } catch {
      setDraft(String(value.limit));
      setError('Could not save this guardrail.');
    } finally {
      setSaving(false);
    }
  }

  function commitLimit() {
    if (!editable || !value.enabled) return;
    const limit = Number(draft);
    if (!Number.isInteger(limit) || limit < 1 || limit > maximum) {
      setDraft(String(value.limit));
      setError(`Enter a whole number from 1 to ${maximum}.`);
      return;
    }
    setDraft(String(limit));
    if (limit !== value.limit) void save({ enabled: true, limit });
  }

  return (
    <div className="border-t border-line py-3 first:border-t-0 first:pt-0">
      <label className="flex cursor-pointer items-start gap-2">
        <input
          type="checkbox"
          checked={value.enabled}
          disabled={!editable}
          className="mt-1 accent-[rgb(var(--color-primary))]"
          onChange={(event) => void save({ ...value, enabled: event.target.checked })}
        />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-1.5 text-sm font-medium text-ink">
            {rail.title}
            {rail.ends && (
              <span className="rounded-full bg-surface-3 px-1.5 py-0.5 font-mono text-[10px] font-normal text-ink-3">
                {rail.ends}
              </span>
            )}
          </span>
          <span className="mt-1 block text-xs leading-relaxed text-ink-2">{rail.blurb}</span>
        </span>
      </label>
      <div className="mt-2 flex items-center gap-2 pl-6">
        <input
          type="number"
          min={1}
          max={maximum}
          value={draft}
          disabled={!editable || !value.enabled}
          aria-label={`${rail.title}: ${rail.unit}`}
          className="w-24 rounded border border-line bg-surface px-2 py-1 text-xs text-ink disabled:opacity-50"
          onChange={(event) => { setDraft(event.target.value); setError(''); }}
          onBlur={commitLimit}
          onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }}
        />
        <span className="text-xs text-ink-3">{rail.unit}</span>
      </div>
      {error && <p role="status" className="mt-2 text-xs text-danger">{error}</p>}
    </div>
  );
}

export function GuardrailsPanel({ legacyDefaults, activeLimits, duplicateReads, saving, onDuplicateReadsChange }: Props) {
  return (
    <div className="rounded-lg border border-line bg-surface-2 p-3">
      <TurnBudget />
      <p className="mb-3 flex items-start gap-1.5 border-t border-line pt-3 text-xs leading-relaxed text-ink-2">
        <ShieldCheck size={14} className="mt-0.5 shrink-0 text-primary" aria-hidden="true" />
        <span>
          Read-only rows show the v55 defaults. Reply retry settings apply to local desktop Chat.
        </span>
      </p>

      {RAILS.map((rail) => {
        const control = activeLimits[rail.key];
        return <Row key={rail.key} rail={rail} control={control} value={control?.value ?? legacyDefaults[rail.key]} />;
      })}

      <div className="border-t border-line pt-3">
        <label className="flex cursor-pointer items-start gap-2">
          <input
            type="checkbox"
            checked={duplicateReads ?? true}
            disabled={duplicateReads === null || saving}
            onChange={(event) => onDuplicateReadsChange(event.target.checked)}
            className="mt-1 accent-[rgb(var(--color-primary))]"
          />
          <span className="min-w-0">
            <span className="block text-sm font-medium text-ink">Collapse repeated reads in one batch</span>
            <span className="mt-1 block text-xs leading-relaxed text-ink-2">
              Identical workspace reads in one reply can refer to the first result to save room in the model&rsquo;s context.
              An intervening command or edit starts a fresh set of reads.
            </span>
          </span>
        </label>
      </div>

    </div>
  );
}
