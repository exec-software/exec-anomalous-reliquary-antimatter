import { useEffect, useState } from 'react';
import { MAX_GUARDRAIL_LIMIT, type GuardrailLimit, type GuardrailSettings, type ThinkingRetryKey, type ThinkingRetrySettings } from '../../types';
import { GuardrailsPanel } from '../developer/GuardrailsPanel';

const LEGACY_DEFAULTS: Omit<GuardrailSettings, 'duplicateReads' | 'turnBudget'> = {
  batchOverrun: { enabled: true, limit: 3 },
  repeatedCalls: { enabled: true, limit: 3 },
  completionClaims: { enabled: true, limit: 3 },
  repeatedValidation: { enabled: true, limit: 3 },
  thinkingRetries: { enabled: true, limit: 2 },
  thinkingOnlyRetries: { enabled: true, limit: 2 },
};

export function GuardrailsSection() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [retries, setRetries] = useState<ThinkingRetrySettings | null>(null);
  const [retryError, setRetryError] = useState('');
  const [repeatedCalls, setRepeatedCalls] = useState<GuardrailLimit | null>(null);
  const [repeatError, setRepeatError] = useState('');
  const [completionClaims, setCompletionClaims] = useState<GuardrailLimit | null>(null);
  const [completionError, setCompletionError] = useState('');
  const [batchOverrun, setBatchOverrun] = useState<GuardrailLimit | null>(null);
  const [batchError, setBatchError] = useState('');
  const [recycledValidation, setRecycledValidation] = useState<GuardrailLimit | null>(null);
  const [validationError, setValidationError] = useState('');

  useEffect(() => {
    let cancelled = false;
    void window.electronAPI.duplicateReads.get().then((stored) => {
      if (!cancelled) setEnabled(stored);
    }).catch(() => {
      if (!cancelled) setError('Could not read the duplicate-read setting.');
    });
    void window.electronAPI.chatThinkingRetries.get().then((stored) => {
      if (!cancelled) setRetries(stored);
    }).catch(() => {
      if (!cancelled) setRetryError('Could not read the Chat reply retry settings.');
    });
    void window.electronAPI.repeatedCalls.get().then((stored) => {
      if (!cancelled) setRepeatedCalls(stored);
    }).catch(() => {
      if (!cancelled) setRepeatError('Could not read the repeated-call setting.');
    });
    void window.electronAPI.chatCompletionClaims.get().then((stored) => {
      if (!cancelled) setCompletionClaims(stored);
    }).catch(() => {
      if (!cancelled) setCompletionError('Could not read the hollow completion claim setting.');
    });
    void window.electronAPI.batchOverruns.get().then((stored) => {
      if (!cancelled) setBatchOverrun(stored);
    }).catch(() => {
      if (!cancelled) setBatchError('Could not read the oversized-batch setting.');
    });
    void window.electronAPI.chatRecycledValidation.get().then((stored) => {
      if (!cancelled) setRecycledValidation(stored);
    }).catch(() => {
      if (!cancelled) setValidationError('Could not read the recycled validation setting.');
    });
    return () => {
      cancelled = true;
    };
  }, []);

  async function apply(next: boolean) {
    setSaving(true);
    setError('');
    try {
      setEnabled(await window.electronAPI.duplicateReads.set(next));
    } catch {
      setError('Could not save the duplicate-read setting.');
    } finally {
      setSaving(false);
    }
  }

  function retryControl(key: ThinkingRetryKey) {
    return {
      value: retries?.[key] ?? null,
      maximum: 16,
      async save(next: GuardrailLimit) {
        const saved = await window.electronAPI.chatThinkingRetries.set(key, next);
        setRetries((current) => ({ ...(current ?? saved), [key]: saved[key] }));
      },
    };
  }

  return (
    <section className="mb-6">
      <h3 className="text-sm font-medium text-ink">Guardrails</h3>
      <p className="mb-3 mt-1 text-xs leading-5 text-ink-3">
        Changes apply to the next message you send.
      </p>
      <GuardrailsPanel legacyDefaults={LEGACY_DEFAULTS} activeLimits={{
        repeatedCalls: {
          value: repeatedCalls,
          maximum: MAX_GUARDRAIL_LIMIT,
          async save(next) { setRepeatedCalls(await window.electronAPI.repeatedCalls.set(next)); },
        },
        batchOverrun: {
          value: batchOverrun,
          maximum: MAX_GUARDRAIL_LIMIT,
          async save(next) { setBatchOverrun(await window.electronAPI.batchOverruns.set(next)); },
        },
        completionClaims: {
          value: completionClaims,
          maximum: 16,
          async save(next) {
            setCompletionClaims(await window.electronAPI.chatCompletionClaims.set(next));
          },
        },
        repeatedValidation: {
          value: recycledValidation,
          maximum: 16,
          async save(next) {
            setRecycledValidation(await window.electronAPI.chatRecycledValidation.set(next));
          },
        },
        thinkingRetries: retryControl('thinkingRetries'),
        thinkingOnlyRetries: retryControl('thinkingOnlyRetries'),
      }} duplicateReads={enabled} saving={saving}
        onDuplicateReadsChange={(next) => void apply(next)} />
      {error && <p className="mt-2 text-xs text-danger">{error}</p>}
      {retryError && <p role="status" className="mt-2 text-xs text-danger">{retryError}</p>}
      {batchError && <p role="status" className="mt-2 text-xs text-danger">{batchError}</p>}
      {repeatError && <p role="status" className="mt-2 text-xs text-danger">{repeatError}</p>}
      {completionError && <p role="status" className="mt-2 text-xs text-danger">{completionError}</p>}
      {validationError && <p role="status" className="mt-2 text-xs text-danger">{validationError}</p>}
    </section>
  );
}
