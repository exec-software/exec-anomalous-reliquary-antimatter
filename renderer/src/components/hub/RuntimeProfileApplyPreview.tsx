import { useEffect, useId, useRef } from 'react';
import type { ModelRuntimeApplyPreview, RuntimeProfileSettings } from '../../../../src/api/modelRuntimeProfiles';

const amount = (value: number) => value.toLocaleString();
const allocation = (value: RuntimeProfileSettings) =>
  `${amount(value.contextTokens)} tokens per slot · ${value.parallel} parallel ${value.parallel === 1 ? 'slot' : 'slots'} · ${amount(value.contextTokens * value.parallel)} total`;

export function RuntimeProfileApplyPreview({ plan, onClose, onConfirm, pending }: {
  plan: ModelRuntimeApplyPreview;
  onClose(): void;
  onConfirm?(): void;
  pending: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const beholdd = plan.bindingKind === 'beholdd';
  useEffect(() => {
    const target = dialog.current;
    const previous = document.activeElement;
    target?.showModal();
    close.current?.focus();
    return () => {
      target?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  return <dialog ref={dialog} aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); if (!pending) onClose(); }}
    className="max-h-[calc(100vh-2rem)] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-xl border border-line bg-surface-2 p-5 text-ink shadow-2xl backdrop:bg-black/60">
    <h2 id={titleId} className="text-sm font-semibold">Apply preview · {plan.profileName}</h2>
    <p className="mt-1 text-xs text-ink-2">Verified {plan.modelId} on {beholdd ? 'the selected Beholdd server' : 'the idle local user service'}.</p>
    <dl className="mt-4 grid grid-cols-[6rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-xs">
      {beholdd ? <><dt className="text-ink-3">Beholdd</dt><dd className="break-all">{plan.endpoint}</dd></> : <>
        <dt className="text-ink-3">User unit</dt><dd className="break-all font-mono">{plan.unit}</dd>
        <dt className="text-ink-3">Unit file</dt><dd className="break-all font-mono">{plan.fragment}</dd>
        <dt className="text-ink-3">Verified listener</dt><dd className="break-all">{plan.endpoint} · PID {plan.processId}</dd>
        <dt className="text-ink-3">Drop-in</dt><dd className="break-all font-mono">{plan.dropIn}</dd>
      </>}
      <dt className="text-ink-3">Current</dt><dd>{allocation(plan.current)}</dd>
      <dt className="text-ink-3">Proposed</dt><dd>{allocation(plan.expected)}</dd>
      {plan.current.modelPath && <><dt className="text-ink-3">Current weights</dt><dd className="break-all font-mono">{plan.current.modelPath}</dd></>}
      {plan.expected.modelPath && <><dt className="text-ink-3">Proposed weights</dt><dd className="break-all font-mono">{plan.expected.modelPath}</dd></>}
    </dl>
    {beholdd && plan.mode !== 'none' ? <>
      <h3 className="mt-4 text-xs font-semibold">{plan.mode === 'restore' ? 'Restore the Beholdd default' : 'Apply this Beholdd profile'}</h3>
      <p className="mt-1 text-xs leading-relaxed text-ink-2">
        {plan.mode === 'restore' ? 'Clear the model’s allocation override in Beholdd.' : 'Send the reviewed window and slot count to Beholdd.'}
        {' '}Beholdd reloads the selected model and verifies its allocation before returning.
      </p>
    </> : !beholdd && plan.mode === 'apply' ? <>
      <h3 className="mt-4 text-xs font-semibold">Proposed switch</h3>
      <p className="mt-1 text-xs leading-relaxed text-ink-2">{plan.rollback.dropInWasAbsent ? 'Create the verified missing drop-in' : 'Replace the verified profile drop-in'}, reload the user service manager, then restart {plan.unit}. Check engine health, listener ownership, model identity and the exact allocation before marking the profile active.</p>
      <h3 className="mt-3 text-xs font-semibold">Rollback</h3>
      <p className="mt-1 text-xs leading-relaxed text-ink-2">{plan.rollback.dropInWasAbsent
        ? 'Restore the original unit configuration by removing the switch’s drop-in, reloading the service manager, and verifying the original allocation.'
        : 'Restore the previous profile’s exact drop-in, reload the service manager, and verify the previous allocation.'} A rollback that needs another restart requires the engine to be idle.</p>
    </> : !beholdd && plan.mode === 'restore' ? <>
      <h3 className="mt-4 text-xs font-semibold">Proposed restore</h3>
      <p className="mt-1 text-xs leading-relaxed text-ink-2">Remove the verified profile drop-in, reload the user service manager, then restart {plan.unit}. Check listener ownership, model identity and the original allocation before marking {plan.profileName} active.</p>
    </> : <p className="mt-4 text-xs text-ink-2">{plan.profileName} is already active.</p>}
    {!beholdd && <details className="mt-3 text-xs text-ink-2">
      <summary className="cursor-pointer">Captured rollback fingerprints</summary>
      <dl className="mt-2 space-y-1">
        <dt className="text-ink-3">Original unit files</dt><dd className="break-all font-mono">{plan.rollback.unitFingerprint}</dd>
        <dt className="text-ink-3">Original command</dt><dd className="break-all font-mono">{plan.rollback.commandFingerprint}</dd>
      </dl>
    </details>}
    {pending && <p role="status" className="mt-3 text-xs text-ink-2">{beholdd ? 'Beholdd is reloading the model and verifying its allocation…' : plan.expected.modelPath
      ? 'Verifying installed weights, then reloading and checking the local engine…'
      : 'Reloading the local engine and verifying its allocation…'}</p>}
    <div className="mt-4 flex justify-end gap-2">
      <button ref={close} type="button" onClick={onClose} disabled={pending}
        className="rounded-md border border-line px-3 py-1.5 text-xs hover:bg-surface-3 disabled:opacity-50">Close preview</button>
      {onConfirm && <button type="button" onClick={onConfirm} disabled={pending}
        className="rounded-md border border-primary/50 bg-primary/10 px-3 py-1.5 text-xs text-primary hover:bg-primary/20 disabled:opacity-50">
        {plan.mode === 'restore' ? `Restore ${plan.profileName}` : 'Apply profile'}
      </button>}
    </div>
  </dialog>;
}
