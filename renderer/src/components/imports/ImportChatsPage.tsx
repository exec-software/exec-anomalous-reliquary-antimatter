import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { FileInput, FolderOpen, FolderSearch, X } from 'lucide-react';
import {
  CHAT_IMPORT_EXTENSIONS, CHAT_IMPORT_FORMATS, CHAT_IMPORT_LABELS, isExternalChatImportSource,
  type ChatImportPreview, type ChatImportResult, type ChatImportSource, type ChatImportsAPI, type ExternalChatImportSource,
} from '../../../../src/api/chatImports';
import type { Project } from '../../types';

interface Props {
  source: ChatImportSource;
  projects: Project[];
  projectId: string;
  threadCount: number;
  onClose(): void;
  onOpenThread(id: string): void;
  onChooseAntimatter?(): void;
  folder?: { api: ChatImportsAPI; hasSidebar: boolean };
}
const pickerHelp: Record<ExternalChatImportSource, string> = {
  claude: 'Export Claude chats from Settings → Privacy, extract the download, and choose conversations.json. For Claude Code, choose JSONL sessions or a project folder under ~/.claude/projects.',
  codex: 'Choose rollout JSONL files or a date folder under ~/.codex/sessions. Archived sessions are in ~/.codex/archived_sessions. The history.jsonl file contains only prompts.',
  opencode: 'Choose an exported OpenCode session JSON file or a folder of exports. To export a session, run this command in a terminal.',
  cursor: 'Choose a Cursor Markdown export for the visible conversation. You can also choose agent transcripts under ~/.cursor/projects. Some JSONL versions mix reasoning with assistant replies.',
  antigravity: 'Choose transcript.jsonl from an Antigravity session with transcript logging enabled. Antimatter copies explicit user prompts and model replies.',
  gemini: 'Choose a Gemini CLI session file or a chats folder under ~/.gemini/tmp. For session journals, Antimatter imports the conversation after edits and rewinds.',
};
const button = 'rounded-md border border-line px-3 py-2 text-xs text-ink-2 hover:bg-surface-3 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:cursor-default disabled:opacity-40';

function subscribeDesktopReady(refresh: () => void) {
  window.addEventListener('antimatter:desktop-window-ready', refresh);
  return () => window.removeEventListener('antimatter:desktop-window-ready', refresh);
}

export function ImportChatsPage({ source, projects, projectId, threadCount, onClose, onOpenThread, onChooseAntimatter, folder }: Props) {
  const api = folder?.api ?? window.electronAPI.chatImports;
  const chooseDefaults = useSyncExternalStore(subscribeDesktopReady, () => api.chooseDefaults, () => undefined);
  const [databaseAvailable, setDatabaseAvailable] = useState(false);
  useEffect(() => {
    if (source !== 'opencode' || folder || !chooseDefaults || !api.databaseAvailable) return;
    let active = true;
    void api.databaseAvailable().catch(() => false).then(available => {
      if (active) setDatabaseAvailable(available);
    });
    return () => { active = false; };
  }, [source, folder, api, chooseDefaults]);
  const previewDefaults = !folder && isExternalChatImportSource(source) && chooseDefaults
    && (source !== 'opencode' || databaseAvailable) ? () => chooseDefaults(source) : null;
  const [previewUnit, setPreviewUnit] = useState<'file' | 'session'>('file');
  const [preview, setPreview] = useState<ChatImportPreview | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [destination, setDestination] = useState(projectId);
  const [sidebarSelected, setSidebarSelected] = useState(false);
  const [restoreGroups, setRestoreGroups] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [result, setResult] = useState<ChatImportResult | null>(null);
  const alive = useRef(true);
  const batch = useRef<string | null>(null);
  const pending = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (batch.current) void api.discard(batch.current).catch(() => undefined);
    };
  }, [api]);
  const capacity = Math.max(0, 200 - threadCount);
  const available = preview?.candidates.filter((item) => !item.alreadyImported) ?? [];
  async function choose(mode: 'files' | 'folder' | 'defaults') {
    if (pending.current) return;
    pending.current = true;
    setBusy(mode === 'defaults' ? 'Waiting for permission and preparing the preview…' : 'Reading selected chats…');
    setError(''); setResult(null);
    try {
      const next = mode === 'defaults' ? await previewDefaults?.() : await api.choose({ source, mode });
      if (!alive.current) { if (next) await api.discard(next.batchId); return; }
      if (next) {
        const previous = batch.current;
        batch.current = next.batchId;
        if (previous && previous !== next.batchId) void api.discard(previous).catch(() => undefined);
        setSidebarSelected(false); setRestoreGroups(false);
        setPreviewUnit(mode === 'defaults' && source === 'opencode' ? 'session' : 'file');
        setPreview(next);
        setSelected([]);
      }
    } catch (cause) {
      if (alive.current) {
        if (batch.current) void api.discard(batch.current).catch(() => undefined);
        batch.current = null; setPreview(null); setSelected([]);
        setError(cause instanceof Error ? cause.message : 'Could not read those chats.');
      }
    }
    finally { pending.current = false; if (alive.current) setBusy(''); }
  }
  async function chooseSidebar() {
    if (!preview || pending.current) return;
    pending.current = true; setBusy('Reading project groups…'); setError('');
    try {
      const added = await api.chooseSidebar(preview.batchId);
      if (added && alive.current) { setSidebarSelected(true); setRestoreGroups(true); }
    } catch (cause) {
      if (alive.current) {
        setSidebarSelected(false); setRestoreGroups(false);
        setError(cause instanceof Error ? cause.message : 'Could not read the project groups.');
      }
    } finally { pending.current = false; if (alive.current) setBusy(''); }
  }
  async function commit() {
    if (!preview || !selected.length || selected.length > capacity || pending.current) return;
    pending.current = true; setBusy('Importing selected chats…'); setError('');
    try {
      const imported = await api.commit({ batchId: preview.batchId, ids: selected, projectId: destination, restoreProjectGroups: restoreGroups });
      batch.current = null;
      if (alive.current) { setResult(imported); setPreview(null); setSelected([]); }
    } catch (cause) { if (alive.current) setError(cause instanceof Error ? cause.message : 'Import failed. No chats were replaced.'); }
    finally { pending.current = false; if (alive.current) setBusy(''); }
  }
  const label = CHAT_IMPORT_LABELS[source];
  const legacy = source === 'antimatter';
  return <div className={folder ? "rounded-lg border border-line bg-surface" : "absolute inset-0 overflow-y-auto bg-surface"}>
    <header className="sticky top-0 z-10 flex items-center gap-2 border-b border-line bg-surface-2 px-4 py-2.5">
      <FileInput size={16} className="text-primary" /><h1 className="text-sm font-semibold text-ink">Import {label} chats</h1>
      <button type="button" onClick={onClose} disabled={!!busy} className={`${button} ml-auto flex items-center gap-1.5 !py-1`}><X size={12} />Done</button>
    </header>
    <div className="mx-auto max-w-3xl space-y-5 px-4 py-5">
      <section aria-labelledby="import-instructions">
        <h2 id="import-instructions" className="text-sm font-medium text-ink">Bring your conversations into Antimatter</h2>
        <p className="mt-2 text-xs leading-5 text-ink-2">Select files, review the list, then choose what to import. Originals stay untouched. Re-importing the same conversation skips it instead of overwriting your Antimatter copy.</p>
        {legacy ? !folder && <p className="mt-2 text-xs leading-5 text-ink-2">Choose conversations.json or the Antimatter v55 profile folder at <code>~/.antimatter</code>. The folder option also restores saved tool arguments and results from tool-activity. Imported tool cards show historical records.</p>
          : <div className="mt-2 space-y-2 text-xs leading-5 text-ink-2">
            <p>{pickerHelp[source]}</p>
            {source === 'opencode' && <>
              <pre className="overflow-x-auto rounded-md border border-line bg-surface-2 p-3 text-ink"><code>opencode export SESSION_ID &gt; session.json</code></pre>
              <p>The file picker accepts exported sessions only. It skips databases, Markdown transcripts and share URLs.</p>
            </>}
          </div>}
        {legacy ? <p className="mt-2 text-xs leading-5 text-ink-3">Review the restored text before continuing a chat with your selected provider.</p>
          : <p className="mt-2 text-xs leading-5 text-ink-3">Antimatter copies text and supported tool history. Imported commands never replay. Attachments stay unloaded. Each chat starts with fresh permissions and no workspace. Review the text for private data before continuing. Continuing sends chat text to your selected provider.</p>}
        {previewDefaults && <p className="mt-2 text-xs leading-5 text-ink-2">{source === 'opencode'
          ? 'To preview up to 200 recent sessions, review the OpenCode database location in the desktop permission dialog. Antimatter opens the database read-only after you approve.'
          : <>To find local {label} chats, review the default locations in the desktop permission dialog. Antimatter reads them only after you approve. You then choose which chats to import.</>}</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {previewDefaults && <button type="button" className={`${button} flex items-center gap-2`} disabled={!!busy} onClick={() => void choose('defaults')}><FolderSearch size={14} />Preview local chats</button>}
          {!folder && <button type="button" className={`${button} flex items-center gap-2`} disabled={!!busy} onClick={() => void choose('files')}><FileInput size={14} />{legacy ? 'Choose conversation file' : 'Choose files'}</button>}
          <button type="button" className={`${button} flex items-center gap-2`} disabled={!!busy} onClick={() => void choose('folder')}><FolderOpen size={14} />{folder ? 'Review conversations' : legacy ? 'Choose v55 profile folder' : source === 'opencode' ? 'Choose export folder' : 'Choose session folder'}</button>
          {!legacy && onChooseAntimatter && <button type="button" className={button} disabled={!!busy} onClick={onChooseAntimatter}>Import from Antimatter v55</button>}
        </div>
        {legacy ? <p className="mt-2 text-[11px] text-ink-3">Up to 32 MiB per snapshot and 24 MiB of imported history in the preview.</p>
          : <p className="mt-2 text-[11px] text-ink-3">Choose {CHAT_IMPORT_EXTENSIONS[source].map((extension) => `.${extension}`).join(' or ')} files. Up to 32 MiB per file, 64 MiB per batch, and 200 session files. Imported chats must fit in the 24 MiB conversation store.</p>}
      </section>
      {busy && <p role="status" className="text-xs text-accent">{busy}</p>}
      {error && <p role="alert" className="rounded-md border border-danger/40 bg-danger/5 p-3 text-xs text-danger">{error}</p>}
      {result && <section aria-label="Import result" className="rounded-md border border-accent/40 bg-accent/5 p-4">
        <p role="status" className="text-sm text-ink">Imported {result.importedThreadIds.length} chat{result.importedThreadIds.length === 1 ? '' : 's'}. {result.skipped ? `${result.skipped} already imported; skipped.` : ''}</p>
        <p className="mt-1 text-xs text-ink-2">{result.sidebarPending ? 'Project groups are pending. Reload the sidebar to finish restoring them.'
          : result.sidebarRevision !== undefined ? 'Find them in Pinned or Recent in their restored project groups.'
          : legacy ? 'Find them in Pinned or Recent for the selected project.' : `Find them in the collapsible ${label} chats section for the selected project.`}</p>
        {!!result.importedThreadIds.length && <button type="button" className={`${button} mt-3`} onClick={() => onOpenThread(result.importedThreadIds[0])}>Open first imported chat</button>}
      </section>}
      {preview && <section aria-labelledby="import-review">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 id="import-review" className="text-sm font-medium text-ink">Review {preview.candidates.length} conversation{preview.candidates.length === 1 ? '' : 's'}</h2><span className="text-xs text-ink-3">{preview.fileCount} {previewUnit}{preview.fileCount === 1 ? '' : 's'} inspected</span></div>
        {!!preview.warnings.length && <details open className="my-3 rounded-md border border-warning/40 bg-warning/5 p-3 text-xs text-ink-2">
          <summary className="cursor-pointer font-medium text-warning">Import notes ({preview.warnings.length})</summary>
          <ul className="mt-2 max-h-40 list-disc space-y-1 overflow-y-auto break-words pl-4">{preview.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
        </details>}
        <fieldset disabled={!!busy} className="mt-3">
          {legacy && <div className="mb-3 flex flex-wrap items-center gap-3 text-xs text-ink-2">
            <button type="button" className={button} onClick={() => void chooseSidebar()}>{folder?.hasSidebar ? 'Read project groups' : sidebarSelected ? 'Choose another sidebar file' : 'Choose sidebar file'}</button>
            {sidebarSelected ? <label className="flex items-center gap-2">
              <input type="checkbox" checked={restoreGroups} onChange={(event) => setRestoreGroups(event.target.checked)} />
              Keep v55 project groups
            </label> : <span>{folder?.hasSidebar ? 'Restore project groups and chat placement from this profile.' : 'Choose the previous application’s sidebar.json to restore project groups and chat placement.'}</span>}
          </div>}
          <label className="flex flex-wrap items-center gap-2 text-xs text-ink-2">Import into project
            <select aria-label="Import into project" disabled={restoreGroups} value={destination} onChange={(event) => setDestination(event.target.value)} className="rounded-md border border-line bg-surface-2 p-2 text-ink">{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select>
          </label>
          <div className="my-3 flex flex-wrap items-center gap-3 text-xs">
            <button type="button" className="text-primary underline disabled:opacity-40" disabled={!available.length || !capacity} onClick={() => setSelected(available.slice(0, capacity).map((item) => item.id))}>Select available ({Math.min(available.length, capacity)})</button>
            <button type="button" className="text-ink-2 underline" onClick={() => setSelected([])}>Clear selection</button>
            <span className="text-ink-3">{selected.length} selected · {capacity} free conversation slots</span>
          </div>
          <div className="max-h-[28rem] overflow-y-auto rounded-md border border-line">
            {preview.candidates.length === 0 && <p className="p-4 text-xs text-ink-2">No supported conversations found. Check the notes above.</p>}
            {preview.candidates.map((item) => <label key={item.id} className="flex items-start gap-3 border-b border-line-soft p-3 last:border-0 hover:bg-surface-2">
              <input type="checkbox" aria-label={`Import ${item.title}`} className="mt-0.5 accent-primary" disabled={item.alreadyImported} checked={selected.includes(item.id)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} />
              <span className="min-w-0"><span className="block break-words text-xs font-medium text-ink">{item.title}</span>
                <span className="mt-1 block text-[11px] text-ink-3">{CHAT_IMPORT_FORMATS[item.format].label} · {item.messageCount} messages · {item.toolCount} tool calls · {item.createdAt > 0 ? new Date(item.createdAt).toLocaleDateString() : 'Date unavailable'}{item.pinned ? ' · Pinned conversation' : ''}{item.messagePinCount ? ` · ${item.messagePinCount} pinned ${item.messagePinCount === 1 ? 'message' : 'messages'}` : ''}{item.hasTextDraft ? ' · Text draft' : ''}{item.alreadyImported ? ' · Already imported' : ''}</span></span>
            </label>)}
          </div>
          <p className="my-3 text-[11px] text-ink-3">Preview expires after 15 minutes. Existing chats, drafts, and pins are never replaced. The current store holds up to 200 conversations.</p>
          {selected.length > capacity && <p role="alert" className="mb-3 text-xs text-danger">Choose fewer conversations. There are {capacity} free slots.</p>}
          <button type="button" disabled={!selected.length || selected.length > capacity} onClick={() => void commit()} className="rounded-md bg-primary px-4 py-2 text-xs font-medium text-on-primary hover:bg-primary-strong disabled:opacity-40">Import {selected.length} selected</button>
        </fieldset>
      </section>}
    </div>
  </div>;
}
