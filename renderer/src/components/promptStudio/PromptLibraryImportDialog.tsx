import { useEffect, useRef, useState } from 'react';
import type { PromptLibraryImportPreview, PromptLibraryImportResult, PromptLibraryMigrationAPI } from '../../../../src/api/promptLibrary';

interface Props {
  preview: PromptLibraryImportPreview;
  migration: PromptLibraryMigrationAPI;
  onCancel(): void;
  onImported(result: PromptLibraryImportResult): void;
}

export function PromptLibraryImportDialog({ preview, migration, onCancel, onImported }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const available = preview.rows.filter((row) => !row.alreadyPresent);
  const existing = preview.rows.length - available.length;

  useEffect(() => {
    const panel = dialog.current;
    panel?.showModal();
    cancel.current?.focus();
    return () => panel?.close();
  }, []);

  const apply = async () => {
    if (busy || selected.length === 0 || selected.length > preview.availableSlots) return;
    setBusy(true);
    setError('');
    try {
      onImported(await migration.commit(preview.receipt, selected));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not import the selected prompts.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog ref={dialog} aria-labelledby="prompt-import-title"
      className="m-auto w-full max-w-md rounded-xl border border-line bg-surface-2 text-ink shadow-2xl backdrop:bg-surface-0/70"
      onCancel={(event) => { event.preventDefault(); if (!busy) onCancel(); }}>
      <form onSubmit={(event) => { event.preventDefault(); void apply(); }}>
        <div className="space-y-3 p-4">
          <h2 id="prompt-import-title" className="text-sm font-semibold">Import prompts from Antimatter v55</h2>
          <p className="text-xs text-ink-2">Select the saved prompts and variable values to copy into Prompt Studio.</p>
          {(existing > 0 || preview.invalid > 0) && <p role="status" className="text-xs text-ink-3">
            {existing > 0 && `${existing} already in your library. `}
            {preview.invalid > 0 && `${preview.invalid} unreadable or duplicate entries skipped.`}
          </p>}
          {available.length > 0 ? <>
            <div className="flex items-center justify-between gap-2 text-xs">
              <button className="text-primary underline disabled:opacity-40" type="button" disabled={busy || preview.availableSlots === 0}
                onClick={() => setSelected(available.slice(0, preview.availableSlots).map((row) => row.id))}>Select available</button>
              <span className="text-ink-3">{selected.length} selected · {preview.availableSlots} slots available</span>
            </div>
            <ul className="max-h-60 overflow-y-auto rounded-md border border-line">
              {available.map((row) => <li key={row.id} className="border-b border-line last:border-b-0">
                <label className="flex min-w-0 items-center gap-2 px-3 py-2 text-xs">
                  <input type="checkbox" checked={selected.includes(row.id)}
                    disabled={busy || (!selected.includes(row.id) && selected.length >= preview.availableSlots)}
                    onChange={(event) => setSelected((previous) => event.target.checked
                      ? [...previous, row.id] : previous.filter((id) => id !== row.id))} />
                  <span className="truncate" title={row.title}>{row.title}</span>
                </label>
              </li>)}
            </ul>
          </> : <p className="text-xs text-ink-2">There are no new prompts to import from this file.</p>}
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
        </div>
        <div className="flex justify-end gap-2 border-t border-line px-4 py-3">
          <button ref={cancel} type="button" disabled={busy} onClick={onCancel}
            className="rounded-md border border-line px-3 py-1.5 text-xs text-ink-2">Cancel</button>
          <button type="submit" disabled={busy || selected.length === 0}
            className="rounded-md bg-primary px-3 py-1.5 text-xs text-on-primary disabled:opacity-40">
            {busy ? 'Importing…' : 'Import selected'}
          </button>
        </div>
      </form>
    </dialog>
  );
}
