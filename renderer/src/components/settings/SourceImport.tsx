import { useEffect, useRef, useState } from 'react';
import { libraryOrderChanged } from '../../../../src/api/libraryOrder';
import type { ModelProfilesImportPreview, SourceImportPreview, SourceMigrationAPI } from '../../../../src/api/sourceImport';
import { sourceActionError } from './SourceList';

interface Props {
  migration: SourceMigrationAPI;
  onChanged(): void;
  folder?: { sources: boolean; profiles: boolean; libraryOrder?: () => Promise<File> };
}

export function SourceImport({ migration, onChanged, folder }: Props) {
  const chooser = useRef<AbortController | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const libraryFile = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState<SourceImportPreview | ModelProfilesImportPreview | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [restore, setRestore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [choosingProfiles, setChoosingProfiles] = useState(false);
  const [importingOrder, setImportingOrder] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const sourcePreview = preview?.kind === 'profiles' ? null : preview;
  const choiceSelected = !!sourcePreview?.choice && selected.includes(sourcePreview.choice.providerId);

  useEffect(() => () => chooser.current?.abort(), []);

  useEffect(() => {
    if (!preview) return;
    const panel = dialog.current;
    panel?.showModal();
    return () => {
      panel?.close();
      void migration.discard(preview.receipt).catch(() => {});
    };
  }, [migration, preview]);

  const choose = async (profiles: boolean) => {
    setBusy(true);
    setChoosingProfiles(profiles);
    setError('');
    setNotice('');
    const operation = new AbortController();
    chooser.current = operation;
    try {
      const reviewed = await migration.choose(operation.signal, profiles);
      if (operation.signal.aborted) return;
      setSelected([]);
      setRestore(false);
      setPreview(reviewed);
    } catch (cause) {
      if (!operation.signal.aborted) setError(sourceActionError(cause));
    } finally {
      if (chooser.current === operation) {
        chooser.current = null;
        if (!operation.signal.aborted) setBusy(false);
      }
    }
  };

  const apply = async () => {
    if (!preview || busy || selected.length === 0) return;
    setBusy(true);
    setError('');
    try {
      if (preview.kind === 'profiles') {
        const result = await migration.commitProfiles(preview.receipt, selected);
        setNotice(`Model profiles imported for ${result.imported} ${result.imported === 1 ? 'model' : 'models'}.`);
      } else {
        const result = await migration.commit(preview.receipt, selected, restore && choiceSelected);
        setNotice(`${result.imported} ${result.imported === 1 ? 'source' : 'sources'} imported.`
          + (result.alreadyPresent ? ` ${result.alreadyPresent} already present.` : '')
          + (result.restoredChoice ? ' Saved model choice restored.' : ''));
        onChanged();
      }
      setPreview(null);
    } catch (cause) {
      setError(sourceActionError(cause));
    } finally {
      setBusy(false);
    }
  };

  const select = (id: string, checked: boolean) => setSelected(current => checked
    ? [...current, id] : current.filter(candidate => candidate !== id));

  const importOrder = async (getFile: () => File | Promise<File>) => {
    setImportingOrder(true);
    setError('');
    setNotice('');
    try {
      const file = await getFile();
      if (file.size > 262_144) throw new Error('The Library order file exceeds 256 KiB.');
      let source: string;
      try { source = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()); }
      catch { throw new Error('The Library order file is unreadable.'); }
      const { imported } = await migration.importLibraryOrder(source);
      if (imported > 0) window.dispatchEvent(new Event(libraryOrderChanged));
      setNotice(imported ? `Library order imported for ${imported} ${imported === 1 ? 'model' : 'models'}.`
        : 'No new Library order entries to import.');
    } catch (cause) {
      setError(sourceActionError(cause));
    } finally {
      setImportingOrder(false);
    }
  };

  const importButton = 'rounded-md border border-line px-2 py-1 text-xs text-ink-2 disabled:opacity-50';
  const importDisabled = busy || importingOrder || !!preview;

  return (
    <div className="py-2">
      <div className="flex flex-wrap gap-2">
        {(!folder || folder.sources) && <button type="button" onClick={() => void choose(false)} disabled={importDisabled} className={importButton}>
          {busy && !preview && !choosingProfiles ? (folder ? 'Reading sources…' : 'Choosing folder…') : folder ? 'Review sources' : 'Import v55 sources'}
        </button>}
        {(!folder || folder.profiles) && <button type="button" onClick={() => void choose(true)} disabled={importDisabled} className={importButton}>
          {busy && !preview && choosingProfiles ? (folder ? 'Reading model profiles…' : 'Choosing folder…') : folder ? 'Review model profiles' : 'Import v55 model profiles'}
        </button>}
        {typeof migration.importLibraryOrder === 'function' && (!folder || folder.libraryOrder) && <>
          <button type="button" disabled={importDisabled} onClick={() => {
            if (folder?.libraryOrder) void importOrder(folder.libraryOrder);
            else libraryFile.current?.click();
          }} className={importButton}>
            {importingOrder ? 'Importing…' : 'Import v55 Library order'}
          </button>
          <input ref={libraryFile} aria-label="Antimatter v55 Library order" type="file" accept=".json,application/json" hidden
            onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              if (file) void importOrder(() => file);
            }} />
        </>}
      </div>
      {notice && <p role="status" className="mt-1 text-xs text-ink-2">{notice}</p>}
      {error && !preview && <p role="alert" className="mt-1 text-xs text-danger">{error}</p>}
      {preview && <dialog ref={dialog} aria-labelledby="v55-source-import-title"
        onCancel={(event) => { event.preventDefault(); if (!busy) setPreview(null); }}
        className="m-auto w-full max-w-lg rounded-xl border border-line bg-surface-2 text-ink backdrop:bg-surface-0/70">
        <form onSubmit={(event) => { event.preventDefault(); void apply(); }}>
          <div className="space-y-3 p-4">
            {preview.kind === 'profiles' ? <>
              <h2 id="v55-source-import-title" className="text-sm font-semibold">Import model profiles from Antimatter v55</h2>
              <p className="text-xs text-ink-2">Copy saved model profiles, request settings, and expected node labels for matching local and HTTPS Chat sources. Set up engine profile links separately.</p>
              {preview.invalid > 0 && <p className="text-xs text-ink-3">{preview.invalid} incompatible or unmatched models skipped.</p>}
              {preview.rows.length > 0 ? <ul className="max-h-64 overflow-auto rounded-md border border-line">
                {preview.rows.map(row => <li key={row.id} className="border-b border-line px-3 py-2 last:border-b-0">
                  <label className="flex gap-2 text-xs">
                    <input type="checkbox" checked={selected.includes(row.id)} disabled={busy || row.alreadyPresent}
                      onChange={event => select(row.id, event.target.checked)} />
                    <span className="min-w-0">
                      <span className="block break-all font-medium">{row.modelId}{row.alreadyPresent ? ' · Profiles already present' : ''}</span>
                      <span className="block break-all text-ink-3">{row.sourceName} · {row.baseUrl}</span>
                      <span className="block break-words text-ink-3">{row.profiles.join(', ')}</span>
                    </span>
                  </label>
                </li>)}
              </ul> : <p className="text-xs text-ink-3">Add or import the original source and model before importing its profiles.</p>}
            </> : <>
              <h2 id="v55-source-import-title" className="text-sm font-semibold">Import sources from Antimatter v55</h2>
              <p className="text-xs text-ink-2">Choose source definitions and manually declared models. Imported connections stay disabled until you enable them. Enter API keys again when required.</p>
              {preview.invalid > 0 && <p className="text-xs text-ink-3">{preview.invalid} unsupported or duplicate definitions skipped.</p>}
              {preview.rows.length > 0 ? <ul className="max-h-64 overflow-auto rounded-md border border-line">
                {preview.rows.map(row => <li key={row.id} className="border-b border-line px-3 py-2 last:border-b-0">
                  <label className="flex gap-2 text-xs">
                    <input type="checkbox" checked={selected.includes(row.id)}
                      disabled={busy || row.alreadyPresent || (!selected.includes(row.id) && selected.length >= preview.availableSlots)}
                      onChange={event => select(row.id, event.target.checked)} />
                    <span className="min-w-0">
                      <span className="block font-medium">{row.name}{row.alreadyPresent ? ' · Already present' : ''}</span>
                      <span className="block break-all text-ink-3">{row.baseUrl} · {row.protocol}</span>
                      {row.models.length > 0 && <span className="block break-all text-ink-3">{row.models.join(', ')}</span>}
                    </span>
                  </label>
                </li>)}
              </ul> : <p className="text-xs text-ink-3">This folder contains no supported source definitions.</p>}
              {preview.choice && <label className="flex gap-2 text-xs text-ink-2">
                <input type="checkbox" checked={restore && choiceSelected} disabled={busy || !choiceSelected}
                  onChange={(event) => setRestore(event.target.checked)} />
                <span>Restore saved model choice <b>{preview.choice.modelId}</b></span>
              </label>}
            </>}
            {error && <p role="alert" className="text-xs text-danger">{error}</p>}
          </div>
          <div className="flex justify-end gap-2 border-t border-line p-3">
            <button type="button" autoFocus disabled={busy} onClick={() => setPreview(null)}
              className="rounded-md border border-line px-3 py-1.5 text-xs">Cancel</button>
            <button type="submit" disabled={busy || selected.length === 0}
              className="rounded-md bg-primary px-3 py-1.5 text-xs text-on-primary disabled:opacity-40">
              {busy ? 'Importing…' : 'Import selected'}
            </button>
          </div>
        </form>
      </dialog>}
    </div>
  );
}
