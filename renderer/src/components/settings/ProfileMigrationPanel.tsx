import { useEffect, useMemo, useRef, useState } from 'react';
import type { ProfileMigrationAPI, ProfileMigrationSelection, ProfileSettingsArtifact } from '../../../../src/api/profileMigration';
import type { PromptLibraryImportPreview } from '../../../../src/api/promptLibrary';
import { validateNotificationsPatch } from '../../../../src/api/notifications';
import { validateAssistantPatch } from '../../../../src/api/setup';
import { readV55Appearance, saveAppearance } from '../../appearance';
import { importV55DesktopPreferences } from '../../desktopPreferences';
import { AgentProfileReview } from '../../plugins/agents/AgentsPanel';
import type { AgentDefinition, Project } from '../../types';
import { ImportChatsPage } from '../imports/ImportChatsPage';
import { PromptLibraryImportDialog } from '../promptStudio/PromptLibraryImportDialog';
import { readV55Profile } from './AboutYouPanel';
import { sourceActionError } from './SourceList';
import { SourceImport } from './SourceImport';

interface Props {
  projects: Project[];
  projectId: string;
  threadCount: number;
  onOpenThread(id: string): void;
  onSourcesChanged(): void;
  onOpenSources(): void;
}

const button = 'rounded-md border border-line px-3 py-1.5 text-xs text-ink-2 hover:bg-surface-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-50';
const section = 'space-y-2 rounded-lg border border-line p-4';
const settings = {
  appearance: { name: 'Appearance', fields: 'theme, colors, and supported appearance preferences' },
  desktop: { name: 'Desktop controls', fields: 'window preferences, send shortcut, and hotkeys' },
  person: { name: 'About you', fields: 'name, pronouns, and About you text' },
  assistant: { name: 'Assistant', fields: 'assistant name and instructions' },
  notifications: { name: 'Notifications', fields: 'notification switches, built-in tone, and volume' },
} as const;
type SettingsSection = Exclude<ProfileSettingsArtifact, 'libraryOrder'>;

async function readPreferences(file: File): Promise<Record<string, unknown>> {
  let document: unknown;
  try { document = JSON.parse(await file.text()); }
  catch { throw new Error(`The previous ${file.name} file is unreadable.`); }
  if (!document || typeof document !== 'object' || Array.isArray(document) || !('version' in document) || document.version !== 1) {
    throw new Error(`Choose version 1 of ${file.name} from the previous Antimatter profile.`);
  }
  return document as Record<string, unknown>;
}

async function importSettings(key: SettingsSection, file: File) {
  if (key === 'appearance') await saveAppearance(await readV55Appearance(file));
  else if (key === 'desktop') await importV55DesktopPreferences(file);
  else if (key === 'person') await window.electronAPI.user.set(await readV55Profile(file));
  else if (key === 'assistant') {
    const patch = validateAssistantPatch((await readPreferences(file)).assistant);
    if (!Object.keys(patch).length) throw new Error('There are no assistant preferences in this profile.');
    await window.electronAPI.setup.updateAssistant(patch);
  } else {
    const document = await readPreferences(file);
    const keys = ['desktop', 'sound', 'soundId', 'volume', 'onlyWhenUnfocused'];
    const patch = validateNotificationsPatch(Object.fromEntries(keys
      .filter((field) => Object.hasOwn(document, field) && (field !== 'soundId' || document[field] !== 'custom'))
      .map((field) => [field, document[field]])));
    if (!Object.keys(patch).length) throw new Error('There are no notification preferences in this profile.');
    await window.electronAPI.notifications.update(patch);
  }
}

function SelectedProfile({ api, selection, onChangeFolder, ...props }: Props & {
  api: ProfileMigrationAPI;
  selection: ProfileMigrationSelection;
  onChangeFolder(): void;
}) {
  const { receipt, folderName, available } = selection;
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<SettingsSection | null>(null);
  const [showChats, setShowChats] = useState(false);
  const [prompts, setPrompts] = useState<PromptLibraryImportPreview | null>(null);
  const [agentFiles, setAgentFiles] = useState<string[] | null>(null);
  const [agent, setAgent] = useState<AgentDefinition | null>(null);
  const pending = useRef(false);
  const alive = useRef(true);
  const sourceAPI = window.electronAPI.providers.migration;
  const promptAPI = window.electronAPI.promptLibrary.migration;
  const chatAPI = window.electronAPI.chatImports;
  const hasSidebar = available.includes('sidebar');
  const sourceMigration = useMemo(() => sourceAPI && ({
    ...sourceAPI,
    async choose(signal: AbortSignal, profiles = false) {
      const preview = await api.sources(receipt, profiles);
      if (!signal.aborted) return preview;
      if (preview) void sourceAPI.discard(preview.receipt).catch(() => {});
      return null;
    },
  }), [api, receipt, sourceAPI]);
  const chatMigration = useMemo(() => ({
    ...chatAPI,
    choose: () => api.chats(receipt),
    chooseSidebar: (batchId: string) => hasSidebar ? api.sidebar(receipt, batchId) : chatAPI.chooseSidebar(batchId),
  }), [api, chatAPI, hasSidebar, receipt]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  useEffect(() => () => {
    if (prompts) void promptAPI?.discard(prompts.receipt).catch(() => {});
  }, [promptAPI, prompts]);

  const run = async (label: string, action: () => Promise<void>) => {
    if (pending.current) return;
    pending.current = true;
    setBusy(label);
    setError('');
    setNotice('');
    try { await action(); }
    catch (cause) { if (alive.current) setError(sourceActionError(cause)); }
    finally { pending.current = false; if (alive.current) setBusy(''); }
  };
  const reviewPrompts = () => run('Reading prompts…', async () => {
    const reviewed = await api.prompts(receipt);
    if (alive.current) setPrompts(reviewed);
    else if (reviewed) void promptAPI?.discard(reviewed.receipt).catch(() => {});
  });
  const withSources = available.includes('sources') || available.includes('models') || available.includes('libraryOrder');
  const settingsSections = (Object.keys(settings) as SettingsSection[]).filter((key) => available.includes(key));

  return <div className="space-y-4">
    <div className="flex flex-wrap items-center gap-3">
      <p className="min-w-0 flex-1 break-all text-sm text-ink">Profile folder <strong>{folderName}</strong></p>
      <button type="button" className={button} disabled={!!busy} onClick={onChangeFolder}>Choose another profile folder</button>
    </div>
    {withSources && sourceMigration && <section className={section} aria-label="Sources and models">
      <h3 className="text-sm font-medium text-ink">Sources and models</h3>
      <p className="text-xs leading-5 text-ink-2">Review the sources first. When you are ready to connect, confirm their endpoints and re-enter any API keys in Models. Model profiles and Library order apply to matching models.</p>
      <SourceImport migration={sourceMigration} onChanged={props.onSourcesChanged} folder={{
        sources: available.includes('sources'), profiles: available.includes('models'),
        libraryOrder: available.includes('libraryOrder') ? () => api.settings(receipt, 'libraryOrder') : undefined,
      }} />
      <button type="button" className={button} onClick={props.onOpenSources}>Open Models settings</button>
    </section>}
    {available.includes('chats') && (showChats
      ? <ImportChatsPage source="antimatter" projects={props.projects} projectId={props.projectId}
          threadCount={props.threadCount} onOpenThread={props.onOpenThread} onClose={() => setShowChats(false)}
          folder={{ api: chatMigration, hasSidebar }} />
      : <section className={section} aria-label="Chats">
          <h3 className="text-sm font-medium text-ink">Chats</h3>
          <p className="text-xs leading-5 text-ink-2">Select conversations to bring over with their saved drafts and pins. You can also restore their project groups.</p>
          <button type="button" className={button} onClick={() => setShowChats(true)}>Open chat import</button>
        </section>)}
    {hasSidebar && !available.includes('chats') &&
      <p className="text-xs text-ink-2">To restore project groups, review chats from the folder containing conversations.json and then select sidebar.json from this folder.</p>}
    {available.includes('prompts') && promptAPI && <section className={section} aria-label="Prompts">
      <h3 className="text-sm font-medium text-ink">Prompts</h3>
      <button type="button" className={button} disabled={!!busy} onClick={() => void reviewPrompts()}>Review prompts</button>
      {prompts && <PromptLibraryImportDialog preview={prompts} migration={promptAPI}
        onCancel={() => setPrompts(null)} onImported={({ imported }) => {
          setPrompts(null);
          setNotice(`Imported ${imported} ${imported === 1 ? 'prompt' : 'prompts'} into Prompt Studio.`);
        }} />}
    </section>}
    {available.includes('agents') && <section className={section} aria-label="Agents">
      <h3 className="text-sm font-medium text-ink">Agents</h3>
      {agent
        ? <AgentProfileReview key={agent.id} agent={agent} onCancel={() => setAgent(null)}
            onSaved={() => { setNotice(`Saved Agent ${agent.name}.`); setAgent(null); }} />
        : agentFiles
          ? agentFiles.length ? <ul className="space-y-2">{agentFiles.map((name) => <li key={name}>
              <button type="button" className={button} disabled={!!busy} onClick={() => void run('Reading Agent…', async () => {
                const reviewed = await api.agent(receipt, name);
                if (alive.current) setAgent(reviewed);
              })}>Review {name}</button>
            </li>)}</ul> : <p className="text-xs text-ink-2">No Agent YAML profiles found.</p>
          : <button type="button" className={button} disabled={!!busy} onClick={() => void run('Reading Agent profiles…', async () => {
              const files = await api.agents(receipt);
              if (alive.current) setAgentFiles(files);
            })}>Find Agent profiles</button>}
    </section>}
    {settingsSections.length > 0 && <section className={section} aria-label="Preferences">
      <h3 className="text-sm font-medium text-ink">Preferences</h3>
      {settingsSections.map((key) => <div className="space-y-2" key={key}>
        <button type="button" className={button} disabled={!!busy} onClick={() => setConfirm(confirm === key ? null : key)}>Import {settings[key].name}</button>
        {confirm === key && <div className="space-y-2 rounded-md border border-line bg-surface-2 p-3">
          <p className="text-xs text-ink-2">Apply the saved {settings[key].fields} from this folder? This replaces any current values for those fields.</p>
          {key === 'notifications' && <p className="text-xs text-ink-2">Choose any custom sound again in General settings.</p>}
          <div className="flex gap-2">
            <button type="button" className={button} disabled={!!busy} onClick={() => setConfirm(null)}>Cancel</button>
            <button type="button" className={button} disabled={!!busy} onClick={() => void run('Importing preferences…', async () => {
              await importSettings(key, await api.settings(receipt, key));
              if (alive.current) { setNotice(`Imported ${settings[key].name}.`); setConfirm(null); }
            })}>Replace {settings[key].name}</button>
          </div>
        </div>}
      </div>)}
    </section>}
    {busy && <p role="status" className="text-xs text-ink-2">{busy}</p>}
    {notice && <p role="status" className="text-xs text-accent">{notice}</p>}
    {error && <p role="alert" className="text-xs text-danger">{error}</p>}
  </div>;
}

export function ProfileMigrationPanel(props: Props) {
  const api = window.electronAPI.profileMigration;
  const chooser = useRef<AbortController | null>(null);
  const [selection, setSelection] = useState<ProfileMigrationSelection | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => () => chooser.current?.abort(), []);
  useEffect(() => () => {
    if (selection) void api?.discard(selection.receipt).catch(() => {});
  }, [api, selection]);

  const choose = async () => {
    if (!api || chooser.current) return;
    const operation = new AbortController();
    chooser.current = operation;
    setChoosing(true);
    setError('');
    try {
      const picked = await api.choose(operation.signal);
      if (operation.signal.aborted) {
        if (picked) void api.discard(picked.receipt).catch(() => {});
      } else setSelection(picked);
    } catch (cause) {
      if (!operation.signal.aborted) setError(sourceActionError(cause));
    } finally {
      chooser.current = null;
      if (!operation.signal.aborted) setChoosing(false);
    }
  };

  if (!api) return <p className="text-xs text-ink-2">Open profile migration in the Antimatter Next desktop window.</p>;
  return <div className="space-y-4">
    <p className="text-xs leading-5 text-ink-2">Choose a folder from your previous Antimatter installation and review what to import. Some installations keep chats and Agents in <code>~/.antimatter</code> and other settings in the application data folder. You can import from each folder in turn.</p>
    {!selection && <button type="button" className={button} disabled={choosing} onClick={() => void choose()}>
      {choosing ? 'Choosing profile folder…' : 'Choose Antimatter profile folder'}
    </button>}
    {selection && <SelectedProfile key={selection.receipt} api={api} selection={selection} onChangeFolder={() => setSelection(null)} {...props} />}
    {error && <p role="alert" className="text-xs text-danger">{error}</p>}
  </div>;
}
