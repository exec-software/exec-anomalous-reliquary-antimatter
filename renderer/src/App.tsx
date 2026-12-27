import { onSurfaceChange } from './surfacePreference';
import { DetachedShellBridge } from './plugins/detached/DetachedShellBridge';
import { ChatSurfaceProvider, createChatOutputs, type ChatSurface, type HostNavigationRequest, type HostPage, type PageControls } from './chatSurface';
import Sidebar from './components/Sidebar/Sidebar';
import { loadSidebarVisibility, SIDEBAR_VISIBILITY_EVENT, SIDEBAR_VISIBILITY_KEY } from './lib/sidebarVisibility';
import { CHAT_VIEW_MODES } from './components/layout/ViewModeSwitch';
import { LambdaShell } from '../../lambda/ui/LambdaShell';
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import { LeftRail } from './components/layout/LeftRail';
import { PanelLeftOpen } from 'lucide-react';
import { WindowChrome } from './components/layout/WindowChrome';
import { useDesktopHotkeys } from './desktopPreferences';
import { useIdleCompaction } from './lib/useIdleCompaction';
import { flushChatNoteDrafts } from './lib/chatNotes';
import { flushDoomSaves } from './lib/doomSaves';
import { flushFormDrafts } from './lib/formDrafts';
import { flushSecurityReviewDrafts } from './lib/securityReviewDrafts';
import { PensieveLibraryPanel } from './components/settings/PensieveLibraryPanel';
import { ClusterPage } from './components/cluster/ClusterPage';
import { FeaturesPage } from './components/features/FeaturesPage';
import { SecurityPage } from './components/security/SecurityPage';
import { ConnectionsPage, connectionDraftBlockers } from './components/connections/ConnectionsPage';
import { ChatHeader } from './components/layout/ChatHeader';
import { ChatHistory } from './components/chat/ChatHistory';
import { ConversationOverlay } from './components/chat/ConversationOverlay';
import { ConversationUiProvider } from './components/chat/conversationUi';
import { PreviewPanelProvider } from './plugins/preview/context';
import { ChatComposer, type ChatComposerHandle } from './components/chat/ChatComposer';
import { HagPreviewNotice } from './components/chat/HagPreviewNotice';
import { HAG_SOURCE_ID } from '../../src/api/hag';
import { hagPreviewHistoryProblem, hagPreviewSubmissionProblem } from './lib/hagPreview';
import { RecoverChatDialog, type RecoverChatOptions } from './components/chat/RecoverChatDialog';
import { EmptyState } from './components/chat/EmptyState';
import { PendingSteer } from './components/chat/PendingSteer';
import { ConfirmDialog } from './components/ConfirmDialog';
import { ChatCoordinationPanel } from './components/ChatCoordinationPanel';
import { BotChatPage, type PublicBotChatDraft } from './components/botChat/BotChatPage';
import { useBotChatState } from './lib/useBotChat';
import { SourceLoadingOverlay } from './components/status/SourceLoadingOverlay';
import { useSourceReadiness } from './components/status/useSourceReadiness';
import { sourceReadinessBlock } from './lib/sourceReadiness';
import { SettingsPage } from './components/settings/SettingsPage';
import { settingsForPage, type SettingsTarget } from './components/settings/navigation';
import { useSidebarWorkspace } from './lib/sidebarWorkspace';
import { ALL_CHATS_PROJECT, UNGROUPED_PROJECT, sidebarDescendants, sidebarProjectForThread } from '../../src/api/sidebar';
import { SetupWizard } from './components/setup/SetupWizard';
import { HagWelcomeDialog } from './components/setup/HagWelcomeDialog';
import { useHagExperimental } from './lib/useHagExperimental';
import { InferenceDebugOverlay } from './components/developer/InferenceDebugOverlay';
import { InferencePromptStatus } from './components/status/InferencePromptStatus';
import { ToastHost } from './components/ToastHost';
import { dismissToast, onToastAction, showToast } from './toasts';
import { operationalError, isOperationalPlaceholder, separateOperationalError } from '../../src/api/operationalErrors';
import { ChatDiagnostics } from './components/chat/ChatDiagnostics';
import { announceFinishedTurn } from './notifications';
import {
  DECLINE_PROJECT_ACTION,
  declineProject,
  LEARN_PROJECT_ACTION,
  learnProjectPrompt,
  offerProjectLearning,
} from './projectLearning';
import { loadDebugOverlay, saveDebugOverlay, useInferenceMetrics } from './lib/inferenceMetrics';
import { DEFAULT_ASSISTANT, type AssistantSettings } from '../../src/api/setup';
import type { RemoteDesktopTurnsSnapshot } from '../../src/api/remoteDesktopTurns';
import { DeveloperPage } from './components/developer/DeveloperPage';
import { ImportChatsPage } from './components/imports/ImportChatsPage';
import { ProfileMigrationPanel } from './components/settings/ProfileMigrationPanel';
import type { ChatImportSource } from '../../src/api/chatImports';
import { MemoryPage } from './components/memory/MemoryPage';
import { EnvironmentPage } from './environment/EnvironmentPage';
import { WhiteboardPage } from './components/whiteboard/WhiteboardPage';
import { AchievementsPage } from './components/achievements/AchievementsPage';
import { record as recordAchievement } from './achievements';
import { UniversePage } from './components/universes/UniversePage';
import { AtomaDock } from './components/universes/AtomaDock';
import { PageErrorBoundary } from './components/PageErrorBoundary';
import { installRendererErrorReporting } from './lib/reportRendererError';
import { PromptStudioPage } from './components/promptStudio/PromptStudioPage';
import type { NewChatOptions } from './components/promptStudio/promptStudio';
import { actions as environmentActions, dirtyFilePaths } from './environment/store';
import { HubPage } from './components/hub/HubPage';
import { Avatar } from './environment/avatar/Avatar';
import { AtlasView } from './components/views/AtlasView';
import { FlowView } from './components/views/FlowView';
import { CodeView } from './components/views/CodeView';
import { ResearchView } from './components/views/ResearchView';
import {
  Dock, DropConsole, FloatingLayer, PluginHostProvider, PluginMenuBar, PluginToolbar,
  PromptSurface, revealToolWindow, ShellProvider, ToolStripe, useToolWindowLayout,
} from './plugins';
import { getAppearance, subscribeAppearance } from './appearance';
import type { ModelSelectionRequest, PluginActionContext, ShellContextValue } from './plugins';
import { coalesceCheckpointWrites, createBoundedCheckpoint, type BoundedCheckpoint } from './lib/boundedCheckpoint';
import { UNTITLED_THREAD_TITLE, conversationPreviews, conversationSubagents, titleAfterSend, type ConversationPreview } from './lib/conversation';
import { conversationRequestMessages } from './lib/requestMessages';
import { prepareRecoveryHistory } from './lib/recoveryHistory';
import { adoptThreadRevisions, mergeHostThread, settleRestoredMessage } from './lib/conversationSync';
import { appendThreadDeltas, createStreamDeltas } from './lib/streamDeltas';
import {
  beginTurn,
  deliverSteer,
  dropSteer,
  endTurn,
  forget as forgetTurn,
  noteAlive,
  noteContext,
  noteError,
  queueSteer,
  reconcileDesktopGuidance,
  runningThreads,
  runOf,
  threadOf,
  turnFor,
  updateStats,
  type LiveTurns,
} from './lib/liveTurns';
import { currentTurns, subscribeTurns, updateTurns } from './lib/liveTurnsStore';
import { reconcileRemoteTurns, remoteTurnForRun, subscribeRemoteTurns } from './lib/remoteDesktopTurns';
import { select as selectTerminal, start as startTerminal } from './plugins/terminal/session';
import { pinThread, restorable, unpinThread } from './lib/pins';
import { restartSnapshotFingerprint, withLiveDraft } from './lib/restartSnapshot';
import { resolveConversationModel } from './lib/modelSelection';
import { thinkingSupport } from '../../src/api/thinking';
import type { ConversationCheckpointReceipt, ThinkingLevel } from '../../src/api/types';
import { followUpSuggestion } from './lib/followUpSuggestion';
import { mergeVoiceGuidance } from './lib/conversationVoice';
import { mergeTypedGuidance } from '../../src/api/typedGuidance';
import type { VoiceGuidance } from '../../src/api/voice';
import { LocalDictationPanel } from './components/chat/LocalDictationPanel';
import { onAvatarVoiceCommand } from '../../src/ui-bridge/avatar';
import { guideLocalChat } from '../../src/ui-bridge/chat';
import { TasksPanel } from './plugins/agents/TasksPanel';
import { actions as agentActions } from './plugins/agents/store';
import { PullRequestsPage } from './components/pullRequests/PullRequestsPage';
import { estimateReasoningTokens, useReasoningStream } from './lib/useReasoningStream';
import { mergeToolActivity as mergeTranscriptToolActivity } from './lib/transcript';
import type {
  AccessSettings,
  AppPage,
  Attachment,
  Draft,
  Message,
  ModelChoice,
  Person,
  PinnedConversation,
  Project,
  ProviderConfig,
  StoredConversations,
  Thread,
  ToolActivity,
  ViewMode,
} from './types';

const VIEW_MODES: ViewMode[] = ['transcript', 'atlas', 'research', 'code', 'flow'];
/** Opens the conversation holding a question the model is waiting on. */
const ASK_OPEN_ACTION = 'ask.open';
const VIEW_MODE_KEY = 'antimatter.viewMode';
const PANEL_KEY = 'antimatter.conversationPanel';
/**
 * Below this much room the transcript column beside the panel would be too narrow to read, so the
 * panel waits to be asked for. The window opens at 1200 wide, which leaves about 876.
 */
const PANEL_MIN_AREA = 840;
/** The gap either side of the panel, which the transcript keeps free as well. */
const PANEL_GUTTER = 32;
/** A run opened beside the transcript only pushes it aside while the column stays this wide. */
const MIN_COLUMN_BESIDE_RUN = 520;
/** Where the model choice lived before the main process kept it. Read once, to carry it over. */
const LEGACY_MODEL_KEY = 'antimatter.model';
const CONVERSATION_SAVE_QUIET_MS = 400;
const CONVERSATION_SAVE_MAX_WAIT_MS = 1_500;
/**
 * The same bound while a turn is streaming.
 *
 * A turn changes the transcript on every token, so the quiet delay never elapses and the max-wait
 * is what decides how often the whole store is rewritten. At 1.5 s that was a rewrite every 1.5 s
 * for the length of the turn, and the main process cannot deliver a token while it serialises.
 * Eight seconds is not a weaker guarantee against losing work — the turn is in its carbon as it
 * happens, and unload flushes — it is one fifth as many rewrites during the only period when
 * anybody is watching the tokens arrive.
 */
const CONVERSATION_SAVE_STREAMING_MAX_WAIT_MS = 8_000;

/**
 * The model you last used, remembered.
 *
 * Without this the app opens on whatever source happens to be first in the list, which is an
 * arbitrary order — and a source that is merely listed is not a source that is running. Landing
 * on a dead one and having the first message fail is a bad way to start, and it says nothing
 * about the model you actually meant to use.
 *
 * The main process keeps it: localStorage is per origin, so each dev server port and the built app
 * remembered a model of their own. A choice still sitting there is moved over once and removed,
 * unless the main process already has one, which wins.
 */
const takeLegacyModelChoice = (): ModelChoice | null => {
  try {
    const stored = JSON.parse(localStorage.getItem(LEGACY_MODEL_KEY) ?? 'null');
    localStorage.removeItem(LEGACY_MODEL_KEY);
    return stored && typeof stored.providerId === 'string' && typeof stored.modelId === 'string' ? stored : null;
  } catch {
    return null;
  }
};

const saveModelChoice = (providerId: string, modelId: string, workloadId?: string) => {
  window.electronAPI.model.set(providerId, modelId, workloadId).catch((error) => console.error('Could not remember the model:', error));
};

const loadModelChoice = async (): Promise<ModelChoice | null> => {
  try {
    const remembered = await window.electronAPI.model.get();
    const legacy = takeLegacyModelChoice();
    if (remembered || !legacy?.providerId) return remembered;
    saveModelChoice(legacy.providerId, legacy.modelId);
    return legacy;
  } catch (error) {
    // Opening on the first source is a worse start, but a far better one than listing no sources.
    console.error('Could not read the remembered model:', error);
    return null;
  }
};

// The chosen view is a per-machine preference; storage can be unavailable, so fall back quietly.
const loadViewMode = (): ViewMode => {
  try {
    const stored = localStorage.getItem(VIEW_MODE_KEY);
    return VIEW_MODES.find((mode) => mode === stored) ?? 'transcript';
  } catch {
    return 'transcript';
  }
};

const loadPanelOpen = (): boolean => {
  try {
    return localStorage.getItem(PANEL_KEY) !== 'closed';
  } catch {
    return true;
  }
};

const createNewThread = (projectId: string, providerId?: string, modelId?: string): Thread => ({
  id: crypto.randomUUID(),
  title: UNTITLED_THREAD_TITLE,
  messages: [],
  projectId,
  createdAt: Date.now(),
  providerId,
  modelId,
  directory: null,
  accessMode: 'ask',
});

// Armed at module load, before any component renders: an error during the first paint is exactly
// the one nobody can otherwise see.
installRendererErrorReporting();

export default function App({ surface: initialSurface = 'legacy' }: { surface?: 'legacy' | 'lambda' } = {}) {
  const [surface, setSurface] = useState(initialSurface);
  const [chatOutputs] = useState(createChatOutputs);
  const lambdaSurface = surface === 'lambda';
  const [assistant, setAssistant] = useState<AssistantSettings>(() => ({ ...DEFAULT_ASSISTANT }));
  const [showSetup, setShowSetup] = useState(false);
  const [setupResolved, setSetupResolved] = useState(!window.electronAPI.setup);
  const hagExperimental = useHagExperimental();
  const [debugOverlay, setDebugOverlay] = useState(loadDebugOverlay);
  const inferenceHistory = useInferenceMetrics();
  const toggleDebugOverlay = () => setDebugOverlay((shown) => {
    saveDebugOverlay(!shown);
    return !shown;
  });
  useEffect(() => {
    if (!window.electronAPI.setup) return;
    let live = true;
    let changed = false;
    const unsubscribe = window.electronAPI.setup.onChanged?.((state) => {
      changed = true;
      if (live) setAssistant(state.assistant);
    });
    void window.electronAPI.setup.get().then((state) => {
      if (!live) return;
      if (!changed) setAssistant(state.assistant);
      if (!changed) setShowSetup(state.showOnStartup);
      setSetupResolved(true);
    }).catch((error) => console.error('Could not read setup:', error));
    return () => { live = false; unsubscribe?.(); };
  }, []);
  const sidebarWorkspace = useSidebarWorkspace(window.electronAPI.sidebar, window.electronAPI.onSidebarChanged);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [threads, setThreads] = useState<Thread[]>(() => [createNewThread(UNGROUPED_PROJECT)]);
  const [activeThreadId, setActiveThreadId] = useState<string>(threads[0].id);
  /** What has been typed into each conversation and not sent, by thread id. */
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  /**
   * False until the stored conversations have been read. Saving before then would write the
   * empty starting state over everything from last time.
   */
  const [hydrated, setHydrated] = useState(false);
  const [activeProjectId, setActiveProjectId] = useState<string>(ALL_CHATS_PROJECT);
  const newChatProjectId = sidebarWorkspace.state.projects.some((project) => project.id === activeProjectId) ? activeProjectId : UNGROUPED_PROJECT;
  const importProjects = useMemo<Project[]>(() => [{ id: UNGROUPED_PROJECT, name: 'Ungrouped', description: '' }, ...sidebarWorkspace.state.projects], [sidebarWorkspace.state.projects]);
  /** Prompt Studio's new-chat choices, kept stable so its project select does not reset each render. */
  const promptStudioProjects = useMemo(
    () => [{ id: UNGROUPED_PROJECT, name: 'Ungrouped' }, ...sidebarWorkspace.state.projects.map(({ id, name }) => ({ id, name }))],
    [sidebarWorkspace.state.projects]
  );
  const promptStudioInbox = sidebarWorkspace.state.projects.some((project) => project.id === 'inbox') ? 'inbox' : UNGROUPED_PROJECT;
  /** Project names by id, so a conversation list can say what a chat is filed under. */
  const projectNames = useMemo(
    () => new Map(sidebarWorkspace.state.projects.map((project) => [project.id, project.name])),
    [sidebarWorkspace.state.projects],
  );
  useEffect(() => {
    if (!sidebarWorkspace.ready) return;
    setActiveProjectId((current) => current === ALL_CHATS_PROJECT || current === UNGROUPED_PROJECT || sidebarWorkspace.state.projects.some((project) => project.id === current) ? current : UNGROUPED_PROJECT);
  }, [sidebarWorkspace.ready, sidebarWorkspace.state.projects]);
  const [pinned, setPinned] = useState<PinnedConversation[]>([]);
  const [threadSearch, setThreadSearch] = useState('');
  const [providers, setProviders] = useState<ProviderConfig[]>([]);
  const [activeProviderId, setActiveProviderId] = useState('');
  const [activeModelId, setActiveModelId] = useState('');
  /**
   * What each conversation's turn is doing, keyed by conversation — see lib/liveTurns.
   *
   * One turn per conversation, any number of conversations at once. The main process has always
   * reserved turns this way; holding one `isStreaming` here is what used to disable the composer
   * in every other chat until the running one finished.
   */
  // Module-scoped, so a Fast Refresh of this component cannot drop a turn main is still running.
  const turns = useSyncExternalStore(subscribeTurns, currentTurns, currentTurns);
  const [sessionStartedAt] = useState(() => Date.now());
  const [access, setAccess] = useState<AccessSettings>({ directory: null, mode: 'ask' });
  const [accessErrors, setAccessErrors] = useState<Record<string, string>>({});
  const [viewMode, setViewMode] = useState<ViewMode>(loadViewMode);
  const [page, setPage] = useState<AppPage>('chat');
  const [surfaceNavigation, setSurfaceNavigation] = useState<HostNavigationRequest>();
  // The active request, drafts and app subscriptions belong to this host. Swap
  // its view in place, including the live composer text between checkpoints.
  useEffect(() => onSurfaceChange((next) => {
    const live = composerRef.current?.currentDraft();
    if (live) setDrafts(current => ({ ...current, [activeThreadId]: live }));
    setSurfaceNavigation(undefined);
    setPage('chat');
    setSurface(next);
  }), [activeThreadId]);
  const openSurfacePage = useCallback((next: AppPage) => {
    if (lambdaSurface && next !== 'chat') setSurfaceNavigation({ kind: 'page', id: next });
    else setPage(next);
  }, [lambdaSurface]);

  /**
   * Navigation taps for the unlock grid. One effect rather than a call on every control that can
   * reach these pages: arriving is what counts, and however you got here is the same arrival.
   */
  useEffect(() => {
    const openedPage = lambdaSurface ? surfaceNavigation?.kind === 'page' && surfaceNavigation.id : page;
    if (openedPage === 'whiteboard') recordAchievement('whiteboard.opened');

  }, [lambdaSurface, page, surfaceNavigation]);

  /**
   * One line per unlock, and then it stops talking about it. The grid in the Desk is where the
   * detail lives; a toast that explained the whole thing would make the second unlock a chore
   * and the fifth an interruption.
   */
  useEffect(() => {
    const api = window.electronAPI?.achievements;
    if (!api?.onUnlocked) return;
    return api.onUnlocked((tile) => {
      if (tile.state !== 'unlocked') return;
      showToast({ tone: 'success', key: `achievement:${tile.id}`, title: `Unlocked — ${tile.name}`, body: tile.description });
    });
  }, []);
  const { state: publicBotChat } = useBotChatState(window.electronAPI.botChat, true);
  const publicBotChatDrafts = useState<Record<string, PublicBotChatDraft>>({});
  const [importSource, setImportSource] = useState<ChatImportSource>('claude');
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [settingsTarget, setSettingsTarget] = useState<SettingsTarget>({ section: 'general' });
  const modelLibraryOpen = settingsTarget.section === 'models' && (page === 'settings'
    || (lambdaSurface && surfaceNavigation?.kind === 'page' && surfaceNavigation.id === 'settings'));
  useEffect(() => { if (modelLibraryOpen) recordAchievement('library.opened'); }, [modelLibraryOpen]);
  const [settingsReturnPage, setSettingsReturnPage] = useState<AppPage>('chat');
  const [dictationActive, setDictationActive] = useState(false);
  const openSettings = useCallback((target?: SettingsTarget) => {
    if (target) setSettingsTarget(target);
    if (page !== 'settings') setSettingsReturnPage(page);
    openSurfacePage('settings');
  }, [page, openSurfacePage]);
  /** When a tool window opens Models, the card choice returns to that tool instead of the chat. */
  const [modelSelection, setModelSelection] = useState<ModelSelectionRequest | null>(null);
  const modelSettingsReturn = useRef<SettingsTarget | null>(null);
  const showModelLibrary = useCallback((request?: ModelSelectionRequest, fromSettings = false) => {
    modelSettingsReturn.current = fromSettings || page === 'settings' ? settingsTarget : null;
    setModelSelection(request ?? null);
    openSettings({ section: 'models' });
  }, [page, settingsTarget, openSettings]);
  const navigatePage = useCallback((target: AppPage) => {
    setModelSelection(null);
    modelSettingsReturn.current = null;
    const settings = settingsForPage(target);
    if (target === 'settings') openSettings();
    else if (settings) openSettings(settings);
    else openSurfacePage(target);
  }, [openSettings, openSurfacePage]);
  /** The conversation the delete dialog is asking about; null when it is closed. */
  const [pendingDelete, setPendingDelete] = useState<Thread | null>(null);
  const [recovery, setRecovery] = useState<{
    thread: Thread;
    runId: string | null;
    folder: { path: string; identity: string } | null;
  } | null>(null);
  /** Optimistic boundary for the main-process conversation repository. */
  const [conversationRevision, setConversationRevision] = useState(0);
  /** Who Antimatter is talking to, so the app can use a name it has been told. */
  const [person, setPerson] = useState<Person | null>(null);
  /** The host resolves each conversation independently of the mutable machine default. */
  const [workspaceState, setWorkspaceState] = useState<{
    threadId: string; path: string; identity?: string; confirmed: boolean; available?: boolean; reason?: string;
  } | null>(null);
  const workspaceRequestRef = useRef(0);
  const workspaceThreadRef = useRef(activeThreadId);
  workspaceThreadRef.current = activeThreadId;
  /** The panel beside the transcript: outputs, subagents and sources. A per-machine preference. */
  const [panelOpen, setPanelOpen] = useState(loadPanelOpen);
  const [compactPanelOpen, setCompactPanelOpen] = useState(false);
  const [coordinationOpen, setCoordinationOpen] = useState(false);
  const [coordinationPending, setCoordinationPending] = useState({ threadId: '', count: 0 });
  const updateCoordinationPending = useCallback((threadId: string, count: number) => {
    setCoordinationPending((current) => current.threadId === threadId && current.count === count ? current : { threadId, count });
  }, []);
  /** The subagent whose run is open in that panel's place, if any. */
  const [openSubagentId, setOpenSubagentId] = useState<string | null>(null);
  /** The selected resource in the dockable Preview tool panel. */
  const [previewSelection, setPreviewSelection] = useState<{ threadId: string; preview: ConversationPreview } | null>(null);
  const [imageEditorThread, setImageEditorThread] = useState<string | null>(null);
  const imageEditorOpen = imageEditorThread !== null && imageEditorThread === activeThreadId;
  // Scope before children render: clearing only in an effect briefly mounts the previous
  // conversation's native page in the new conversation's panel.
  const openPreview = previewSelection?.threadId === activeThreadId ? previewSelection.preview : null;
  const [conversationWidth, setConversationWidth] = useState(0);
  const [restartPreparing, setRestartPreparing] = useState<{ requestId: string; version: string } | null>(null);
  /*
    The conversation area, as an element rather than a ref.

    A ref plus an effect only attaches the observer if the element happens to be mounted the one
    time the effect runs. The area now lives inside whatever the shell renders -- a card under
    Lambda, which mounts after the shell -- so the ref was null when the effect looked, the
    width stayed zero, and the panel of runs "did not fit" beside a conversation nine hundred
    pixels wide. A callback ref re-runs the effect whenever the element itself changes, which is
    the question actually being asked.
  */
  const [conversationArea, setConversationArea] = useState<HTMLDivElement | null>(null);
  const appRootRef = useRef<HTMLDivElement>(null);

  const toggleSurfaceTool = useCallback((id: string) => setSurfaceNavigation({ kind: 'tool', id, toggle: true }), []);
  const toolWindows = useToolWindowLayout(lambdaSurface ? toggleSurfaceTool : undefined);
  // Whether the prompt sits in the widget band or floats over the conversation.
  const promptDock = useSyncExternalStore(subscribeAppearance, getAppearance, getAppearance).promptDock;
  const toolWindowsRef = useRef(toolWindows);
  toolWindowsRef.current = toolWindows;
  const showSurfaceTool = useCallback((id: string) => {
    if (lambdaSurface) setSurfaceNavigation({ kind: 'tool', id });
    else revealToolWindow(toolWindowsRef.current, id);
  }, [lambdaSurface]);
  const revealPreview = useCallback(() => showSurfaceTool('preview.viewer'), [showSurfaceTool]);
  /**
   * A command shows the console; it does not move it.
   *
   * This floated it, which is how a docked console came out of its anchor on every command a turn
   * ran — see `revealToolWindow`. Whether it is docked, floating, or put away is the person's
   * arrangement, and it survives the turn now.
   */
  const revealTerminal = useCallback(() => showSurfaceTool('terminal.shell'), [showSurfaceTool]);

  useEffect(() => window.electronAPI.onTerminalCommand((session) => {
    // Select it either way, so the console already has the session when it is opened; only a
    // command that will prompt for input is allowed to put the console in front of the person.
    if (session.needsInput) revealTerminal();
    void selectTerminal(session.id, { automatic: true }).catch((error) => console.error('Could not show command terminal:', error));
  }), [revealTerminal]);

  const { append: appendReasoning, read: readReasoning, take: takeReasoning } = useReasoningStream();

  const composerRef = useRef<ChatComposerHandle>(null);
  const composerHandoff = useRef<{ threadId: string; draft: Draft } | null>(null);
  const [hagComposerHeight, setHagComposerHeight] = useState(112);
  const restartPreparingRef = useRef<{ requestId: string; version: string } | null>(null);
  const turnsRef = useRef(turns);
  const pageRef = useRef(page);
  /**
   * Runs the person stopped themselves.
   *
   * A stopped turn settles through the same path as one that ran to the end, and from there the
   * two are indistinguishable. Someone who just pressed Stop was looking at the window, so
   * announcing it to them would be the app telling them what they had done.
   */
  const stoppedRunsRef = useRef(new Set<string>());
  const receivedResponseRef = useRef(new Map<string, { content: string; chunks: number; firstTokenAt: number }>());
  const voiceGuidanceRef = useRef(new Map<string, {
    threadId: string; responseId: string; accepted: boolean; remote: boolean; entry: VoiceGuidance;
  }>());
  const pendingDispatchRef = useRef(new Map<string, { cancelled: boolean }>());
  const accessUpdateSequenceRef = useRef(new Map<string, number>());
  const conversationSnapshotRef = useRef({ revision: conversationRevision, threads, activeThreadId, pinned, drafts });
  const hydratedRef = useRef(hydrated);
  const conversationCheckpointRef = useRef<BoundedCheckpoint | null>(null);
  const projectedStreamThreads = useRef<{ base: Thread[]; threads: Thread[] } | null>(null);
  const lastConversationSaveRef = useRef<Promise<ConversationCheckpointReceipt | StoredConversations> | null>(null);
  const latestHostConversationsRef = useRef<StoredConversations | null>(null);
  const restoringScopedConversationsRef = useRef<{
    threads: Map<string, { revision: number; thread: Thread }>;
    latest: StoredConversations | null;
  } | null>({ threads: new Map(), latest: null });
  const remoteTurnsRevisionRef = useRef(-1);
  conversationSnapshotRef.current = { revision: conversationRevision, threads, activeThreadId, pinned, drafts };
  hydratedRef.current = hydrated;
  turnsRef.current = turns;
  pageRef.current = page;

  useEffect(() => {
    const pasteIntoChat = (event: ClipboardEvent) => {
      if (event.defaultPrevented || !event.clipboardData || pageRef.current !== 'chat' ||
          !hydratedRef.current || restartPreparingRef.current) return;
      if (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable], [role="textbox"]')) return;
      if (document.querySelector('dialog[open], [aria-modal="true"]')) return;
      const composer = composerRef.current;
      if (!composer?.attachClipboardImages(event.clipboardData)) return;
      event.preventDefault();
      composer.focus();
    };
    window.addEventListener('paste', pasteIntoChat);
    return () => window.removeEventListener('paste', pasteIntoChat);
  }, []);

  /**
   * Every change to the turn map goes through here, so the ref leads the state by exactly the
   * changes made since the last render.
   *
   * Without that lead, two submits in the same tick would both read a map with no run in it and
   * both dispatch — which is what the single synchronous response-id ref used to prevent back
   * when there was only one turn to prevent it for. Subscriptions registered once read the ref
   * for the same reason they always did: they must not be torn down and rebuilt per token.
   */
  const changeTurns = useCallback((change: (turns: LiveTurns) => LiveTurns) => {
    turnsRef.current = updateTurns(change);
  }, []);

  useEffect(() => {
    if (projectedStreamThreads.current?.base !== threads) projectedStreamThreads.current = null;
  }, [threads]);

  const streamDeltas = useMemo(() => createStreamDeltas((deltas) => {
    const base = conversationSnapshotRef.current.threads;
    const projection = projectedStreamThreads.current;
    const previous = projection?.base === base ? projection.threads : base;
    const next = appendThreadDeltas(previous, deltas);
    if (next !== previous) projectedStreamThreads.current = { base, threads: next };
    setThreads((current) => current === previous ? next : appendThreadDeltas(current, deltas));
    changeTurns((current) => {
      for (const delta of deltas.values()) {
        current = updateStats(current, delta.id, (stats) => ({
          ...stats,
          phase: 'streaming',
          firstTokenAt: stats.firstTokenAt || delta.firstAt,
          lastTokenAt: delta.lastAt,
          chunks: stats.chunks + delta.chunks,
          chars: stats.chars + delta.chars,
          // Text arrived; the source is no longer loading.
          aliveNote: undefined,
        }));
      }
      return current;
    });
  }, {
    set: (callback, delay) => window.setTimeout(callback, delay),
    clear: (timer) => window.clearTimeout(timer),
  }), [changeTurns]);

  const liveConversationSnapshot = useCallback(() => {
    const snapshot = conversationSnapshotRef.current;
    // A checkpoint can run before a batch is published or before React commits it. For
    // window close, preserve both the text React has been given and the buffer still waiting.
    const projection = projectedStreamThreads.current;
    const base = projection?.base === snapshot.threads ? projection.threads : snapshot.threads;
    const threads = appendThreadDeltas(base, streamDeltas.read());
    return threads === snapshot.threads ? snapshot : { ...snapshot, threads };
  }, [streamDeltas]);

  const saveVoiceGuidance = useCallback((runId: string) => {
    const receipt = voiceGuidanceRef.current.get(runId);
    if (!receipt?.accepted) return;
    const { threadId, responseId, entry } = receipt;
    if (!conversationSnapshotRef.current.threads.some((thread) => thread.id === threadId &&
      thread.messages.some((message) => message.id === responseId))) return;
    if (entry.status !== 'queued') voiceGuidanceRef.current.delete(runId);
    setThreads((current) => current.map((thread) => thread.id !== threadId ? thread : {
      ...thread, messages: thread.messages.map((message) => message.id !== responseId ? message : {
        ...message, meta: { createdAt: entry.at, ...message.meta,
          voiceGuidance: mergeVoiceGuidance(message.meta?.voiceGuidance ?? [], entry),
        },
      }),
    }));
  }, []);

  const finishVoiceGuidance = useCallback((runId: string, status: 'delivered' | 'undelivered', note?: string) => {
    const receipt = voiceGuidanceRef.current.get(runId);
    if (!receipt || (note !== undefined && receipt.entry.text !== note)) return;
    if (receipt.entry.status !== 'delivered') receipt.entry = { ...receipt.entry, status };
    saveVoiceGuidance(runId);
  }, [saveVoiceGuidance]);

  const restoreSteerDraft = useCallback((threadId: string, runId: string | null, note: string, editing = false) => {
    const snapshot = conversationSnapshotRef.current;
    if (!snapshot.threads.some((thread) => thread.id === threadId)) return;
    const prependDraft = (draft: Draft = { text: '', attachments: [] }): Draft =>
      draft.text.trim() === note || draft.text.startsWith(`${note}\n\n`)
        ? draft : { ...draft, text: [note, draft.text].filter(Boolean).join('\n\n') };
    const composer = snapshot.activeThreadId === threadId && pageRef.current === 'chat' ? composerRef.current : null;
    if (composer) {
      const draft = prependDraft(composer.currentDraft());
      composer.setText(draft.text);
      setDrafts((previous) => ({ ...previous, [threadId]: draft }));
    } else {
      setDrafts((previous) => ({ ...previous, [threadId]: prependDraft(previous[threadId]) }));
    }
    if (editing) {
      composer?.focus();
      return;
    }
    showToast({ tone: 'warning', title: 'Steering was interrupted', body: 'Your note is back in the chat draft.',
      key: `steer-draft:${runId ?? threadId}` });
  }, []);

  // A phone owns its turn in main, including when this renderer was opened after it started.
  // Subscribe before the initial read so a slow read cannot undo a newer lifecycle event.
  const applyRemoteTurns = useCallback((snapshot: RemoteDesktopTurnsSnapshot) => {
    if (snapshot.revision < remoteTurnsRevisionRef.current) return;
    remoteTurnsRevisionRef.current = snapshot.revision;
    const before = turnsRef.current;
    const incoming = new Set(snapshot.turns.map((turn) => turn.runId));
    for (const turn of Object.values(before)) {
      if (turn.remote && turn.runId && !incoming.has(turn.runId)) streamDeltas.flush(turn.runId);
    }
    changeTurns((current) => reconcileRemoteTurns(current, snapshot, providers, Date.now()));
    for (const { threadId, runId, steering } of snapshot.turns) {
      const previous = before[threadId]?.steer;
      if (previous?.pairedNoteId && !previous.delivered && steering?.id === previous.pairedNoteId &&
        steering.state === 'discarded') {
        restoreSteerDraft(threadId, runId, previous.note);
      }
      const voice = voiceGuidanceRef.current.get(runId);
      if (voice?.remote && steering && steering.id === voice.entry.id) {
        if (steering.state === 'delivered') finishVoiceGuidance(runId, 'delivered');
        else if (steering.state === 'discarded') finishVoiceGuidance(runId, 'undelivered');
      }
      const steer = turnsRef.current[threadId]?.steer;
      if (steer?.pairedNoteId && steer.delivered && !before[threadId]?.steer?.delivered) {
        window.setTimeout(() => changeTurns((current) => dropSteer(current, steer.runId, steer)), 1800);
      }
    }
    for (const [threadId, turn] of Object.entries(before)) {
      if (!turn.remote || !turn.runId || Object.values(turnsRef.current).some((current) => current.runId === turn.runId)) continue;
      const voice = voiceGuidanceRef.current.get(turn.runId);
      const ending = snapshot.finished?.runId === turn.runId ? snapshot.finished.steering : undefined;
      finishVoiceGuidance(turn.runId, ending?.id === voice?.entry.id && ending?.state === 'delivered' ? 'delivered' : 'undelivered');
      const steer = turn.steer;
      if (steer && !steer.delivered && steer.pairedNoteId &&
        !(ending?.id === steer.pairedNoteId && ending.state === 'delivered')) {
        restoreSteerDraft(threadId, turn.runId, steer.note);
      }
      takeReasoning(turn.remote.responseMessageId);
      stoppedRunsRef.current.delete(turn.runId);
    }
  }, [changeTurns, finishVoiceGuidance, providers, streamDeltas, takeReasoning, restoreSteerDraft]);
  useEffect(() => subscribeRemoteTurns({
    snapshot: () => window.electronAPI.chat.remoteTurns(),
    subscribe: (listener) => window.electronAPI.onRemoteTurnsChanged(listener),
  }, applyRemoteTurns, (error) => console.error('Could not read phone-started turns:', error)), [applyRemoteTurns]);

  if (!conversationCheckpointRef.current) {
    const saveLatest = coalesceCheckpointWrites(async () => {
      const base = liveConversationSnapshot();
      const snapshot = withLiveDraft(base, base.activeThreadId, composerRef.current?.currentDraft() ?? null);
      const conversations = window.electronAPI.conversations;
      const saved = await (conversations.checkpoint?.(snapshot) ?? conversations.save(snapshot));
      const savedRevision = saved.revision ?? 0;
      setConversationRevision((current) => Math.max(current, savedRevision));
      setThreads((current) => adoptThreadRevisions(current, snapshot.threads, saved.threads ?? []));
      // A queued checkpoint can start before React renders the assigned revisions.
      const latest = conversationSnapshotRef.current;
      conversationSnapshotRef.current = { ...latest, revision: Math.max(latest.revision, savedRevision),
        threads: adoptThreadRevisions(latest.threads, snapshot.threads, saved.threads ?? []) };
      // Compact checkpoints schedule archive promotion in the bridge using
      // the sent messages and acknowledged revisions. Older hosts return all rows.
      if ('activeThreadId' in saved) conversations.archiveCheckpoint?.(saved);
      return saved;
    });
    conversationCheckpointRef.current = createBoundedCheckpoint(
      () => {
        const saving = saveLatest();
        if (lastConversationSaveRef.current === saving) return;
        lastConversationSaveRef.current = saving;
        void saving.catch((error) => console.error('Could not save conversations:', error));
      },
      {
        quietMs: CONVERSATION_SAVE_QUIET_MS,
        // Read per burst: a checkpoint during a streaming turn is bounded differently from one
        // after a keystroke. Reads the ref rather than state, because the checkpoint is created
        // once and must see the turn that is running now.
        maxWaitMs: () =>
          Object.values(turnsRef.current).some((turn) => turn.stats?.phase === 'streaming')
            ? CONVERSATION_SAVE_STREAMING_MAX_WAIT_MS
            : CONVERSATION_SAVE_MAX_WAIT_MS,
      },
      {
        now: () => performance.now(),
        set: (callback, delayMs) => window.setTimeout(callback, delayMs),
        clear: (timer) => window.clearTimeout(timer),
      }
    );
  }

  const checkpointForCoordination = useCallback(async (threadId: string) => {
    if (!hydratedRef.current) throw new Error('Conversations are still loading. Try again shortly.');
    if (restartPreparingRef.current) throw new Error('Antimatter is preparing to restart.');
    conversationCheckpointRef.current?.cancel();
    // Absorb a pending checkpoint before reading its revision for the explicit write.
    await lastConversationSaveRef.current?.catch(() => undefined);
    const expected = conversationSnapshotRef.current.threads.find((thread) => thread.id === threadId);
    if (!expected) throw new Error('This chat is no longer available.');
    conversationCheckpointRef.current?.flush(true);
    const saved = await lastConversationSaveRef.current;
    const persisted = saved?.threads.find((thread) => thread.id === threadId);
    const latest = conversationSnapshotRef.current.threads.find((thread) => thread.id === threadId);
    if (!persisted || !latest || (persisted.directory ?? null) !== (expected.directory ?? null) || (latest.directory ?? null) !== (expected.directory ?? null)) {
      throw new Error('The chat’s working folder changed while saving. Review it and try again.');
    }
  }, []);

  const activeThread = threads.find((thread) => thread.id === activeThreadId) ?? null;
  const activeThreadProject = activeThread ? sidebarProjectForThread(sidebarWorkspace.state, activeThread) : null;
  useEffect(() => {
    if (!sidebarWorkspace.ready || !activeThreadProject) return;
    setActiveProjectId((current) => current === ALL_CHATS_PROJECT || sidebarDescendants(sidebarWorkspace.state, current).has(activeThreadProject) ? current : activeThreadProject);
  }, [activeThreadId, activeThreadProject, sidebarWorkspace.ready, sidebarWorkspace.state]);
  const currentWorkspaceState = workspaceState?.threadId === activeThreadId ? workspaceState : null;
  const workspace = activeThread?.workspaceBinding?.path ?? activeThread?.directory ?? currentWorkspaceState?.path ?? null;
  const workspaceConfirmed = activeThread?.workspaceBinding?.confirmed ??
    (activeThread?.directory ? true : currentWorkspaceState?.confirmed ?? false);
  const conversationModel = useMemo(
    () => resolveConversationModel(providers, activeProviderId, activeModelId, activeThread),
    [providers, activeProviderId, activeModelId, activeThread?.providerId, activeThread?.modelId]
  );
  const resolvedProvider = conversationModel.provider;
  const selectedModel = conversationModel.model;
  const thinking = resolvedProvider && resolvedProvider.id !== HAG_SOURCE_ID && selectedModel
    ? thinkingSupport(resolvedProvider, selectedModel.id) : null;
  const thinkingOverride = activeThread?.thinkingOverride;
  const thinkingLevel = thinkingOverride && thinkingOverride.providerId === resolvedProvider?.id &&
    thinkingOverride.modelId === selectedModel?.id && thinking?.levels.includes(thinkingOverride.level)
    ? thinkingOverride.level : undefined;
  const changeThinkingLevel = (level?: ThinkingLevel) => {
    if (!resolvedProvider || !selectedModel || !thinking || (level !== undefined && !thinking.levels.includes(level))) return;
    const override = level && level !== 'default'
      ? { providerId: resolvedProvider.id, modelId: selectedModel.id, level } : undefined;
    setThreads((current) => current.map((thread) => thread.id === activeThreadId
      ? { ...thread, thinkingOverride: override } : thread));
  };
  const modelUnavailableReason = conversationModel.unavailableReason;
  const hagHistoryBlockedReason = hagPreviewHistoryProblem(resolvedProvider?.id, activeThread?.messages ?? []);
  // Keep new requests out of a loading source without trapping Stop or model navigation.
  const { readiness, loadingSince } = useSourceReadiness(resolvedProvider?.id);
  const sourceLoading = readiness.state === 'loading' && loadingSince !== null;
  // An installed, app-manageable idle engine is startable: its first turn performs startup.
  // Unreachable remains reserved for sources whose startup cannot be verified or controlled.
  const sourceUnreachable = readiness.state === 'unreachable';
  const sourceBlockedReason = sourceReadinessBlock(readiness);
  const pinnedMessageIds = useMemo(
    () => new Set(pinned.filter((entry) => entry.threadId === activeThreadId).map((entry) => entry.messageId)),
    [pinned, activeThreadId]
  );
  /** The open conversation's turn — idle, running, or settled with its last result still on it. */
  const activeTurn = turnFor(turns, activeThreadId);
  const visibleSteer = activeTurn.steer?.runId === activeTurn.runId ? activeTurn.steer : null;
  const steerTarget = activeTurn.remote && activeThreadId && visibleSteer?.pairedNoteId
    ? { threadId: activeThreadId, responseMessageId: activeTurn.remote.responseMessageId, noteId: visibleSteer.pairedNoteId }
    : visibleSteer?.guidanceId;
  const activeThreadIsStreaming = activeTurn.runId !== null;
  useIdleCompaction(hydrated ? activeThreadId : null, activeThreadIsStreaming);
  const activeInferenceEvents = inferenceHistory[activeTurn.runId ?? activeTurn.remote?.runId ?? [...(activeThread?.messages ?? [])].reverse().find((message) => message.role === 'assistant')?.id ?? ''] ?? [];
  const currentInference = activeInferenceEvents.at(-1)?.metrics;
  const workingThreads = useMemo(() => new Set(runningThreads(turns)), [turns]);

  /**
   * Update access settings and persist them to the active thread.
   */
  const updateAccess = useCallback((newAccess: AccessSettings) => {
    const threadId = activeThread?.id ?? null;
    const sequence = (accessUpdateSequenceRef.current.get(threadId ?? '') ?? 0) + 1;
    accessUpdateSequenceRef.current.set(threadId ?? '', sequence);
    if (threadId) setAccessErrors((current) => ({ ...current, [threadId]: '' }));
    setAccess(newAccess);
    // A turn already running read its permissions when it was dispatched. Tell it about the
    // change too, or the control does nothing until the turn is abandoned and started again —
    // which is exactly when someone reaches for it.
    const runId = runOf(turnsRef.current, threadId);
    if (runId) void window.electronAPI.chat.setAccess(runId, newAccess.mode).catch((error) => {
      console.error('Could not change running-turn permissions:', error);
      if (!threadId || sequence !== accessUpdateSequenceRef.current.get(threadId)) return;
      // An IPC failure is not evidence that the host rolled back. Keep the saved choice,
      // explicitly mark the live state uncertain, and retain the warning across chat switches.
      setAccessErrors((current) => ({ ...current, [threadId]: 'Could not confirm live permissions. Retry the selection or stop the current turn. Your selection is saved for later turns.' }));
    });
    if (activeThread) {
      setThreads((prev) =>
        prev.map((thread) => {
          if (thread.id !== activeThread.id) return thread;
          return { ...thread, accessMode: newAccess.mode, directory: newAccess.directory,
            ...((thread.directory || null) !== (newAccess.directory || null) ? { workspaceBinding: null } : {}) };
        })
      );
    }
  }, [activeThread]);

  /**
   * Sync access settings with the active thread's saved settings.
   * This ensures that when a conversation is restored, its access settings are used
   * instead of resetting to defaults.
   */
  useEffect(() => {
    if (activeThread) {
      setAccess({
        directory: activeThread.directory ?? null,
        mode: activeThread.accessMode ?? 'ask',
      });
    }
  }, [activeThread?.id, activeThread?.accessMode, activeThread?.directory]);

  /**
   * The host API tool windows read. It is assembled here because this is where the shell's own
   * state lives; a plugin sees what the user is looking at and nothing else.
   */
  const shell = useMemo<ShellContextValue>(
    () => ({
      workspace,
      workspaceReady: hydrated,
      agentTaskWorkspace: hydrated && activeThread?.workspaceBinding?.confirmed && activeThread.workspaceBinding.identity
        && activeThread.workspaceBinding.path === workspace
        ? { threadId: activeThread.id, path: activeThread.workspaceBinding.path, identity: activeThread.workspaceBinding.identity }
        : undefined,
      agentTaskWorkspaceWriteGrant: activeThread?.accessMode !== 'read' ? activeThread?.workspaceBinding?.grantId : undefined,
      // Null while the conversation is empty: a panel offering to file "New Conversation" with
      // nothing in it is a trap, not a feature.
      conversation: activeThread?.messages.length
        ? {
            id: activeThread.id,
            title: activeThread.title,
            transcript: () =>
              activeThread.messages
                .filter((message) => message.content.trim())
                .map((message) => `${message.role}: ${message.content}`)
                .join('\n\n'),
          }
        : null,
      sources: { providers, activeProviderId, activeModelId: selectedModel?.id ?? '' },
      selectProvider: (id: string) => handleSelectProvider(id),
      openPage: navigatePage,
      openModelLibrary: showModelLibrary,
      draftReview: (prompt: string, reviewWorkspace?: string) => {
        if (reviewWorkspace && reviewWorkspace !== workspace) {
          const next = { ...createNewThread(newChatProjectId, activeProviderId, activeModelId),
            directory: reviewWorkspace, accessMode: 'read' as const };
          setThreads((current) => [next, ...current]);
          setDrafts((current) => ({ ...current, [next.id]: { text: prompt, attachments: [] } }));
          setActiveThreadId(next.id);
          setPage('chat');
          return;
        }
        const live = composerRef.current?.currentDraft();
        if (live) {
          // The mounted composer owns its current text; its persisted draft is debounced.
          const next = { ...live, text: [live.text, prompt].filter(Boolean).join('\n\n') };
          composerRef.current?.setText(next.text);
          setDrafts((current) => ({ ...current, [activeThreadId]: next }));
        } else {
          setDrafts((current) => {
            const draft = current[activeThreadId] ?? { text: '', attachments: [] };
            return { ...current, [activeThreadId]: { ...draft, text: [draft.text, prompt].filter(Boolean).join('\n\n') } };
          });
        }
        setPage('chat');
      },
    }),
    // selectProvider closes over a handler declared below; it is only ever called from a click,
    // long after this render, so the binding is resolved by then.
    [workspace, hydrated, access.directory, newChatProjectId, activeModelId, activeThreadId, activeThread, providers, activeProviderId, selectedModel?.id, navigatePage, showModelLibrary]
  );

  const openPluginSettings = useCallback((id: string) => {
    setModelSelection(null);
    modelSettingsReturn.current = null;
    openSettings({ section: 'plugins', detail: `plugin-${id}` });
  }, [openSettings]);
  const pluginContext = useMemo<PluginActionContext>(() => ({
    shell, page, openToolWindow: lambdaSurface ? showSurfaceTool : toolWindows.show, openPluginSettings,
  }), [shell, page, lambdaSurface, showSurfaceTool, toolWindows.show, openPluginSettings]);

  const refreshProviders = useCallback(() => {
    Promise.all([window.electronAPI.providers.list(), loadModelChoice()])
      .then(([loaded, remembered]) => {
        setProviders(loaded);
        setActiveProviderId((current) => {
          if (loaded.some((provider) => provider.id === current)) return current;
          // Prefer what was last used over whatever happens to be first in the list.
          const preferred = remembered && loaded.find((provider) => provider.id === remembered.providerId);
          if (preferred) {
            setActiveModelId(preferred.models.some((model) => model.id === remembered.modelId) ? remembered.modelId : '');
            return preferred.id;
          }
          return loaded[0]?.id ?? '';
        });
      })
      .catch(console.error);
  }, []);

  // The main process also owns conversations changed by a paired device. Merge only the named
  // thread so an unrelated local draft or in-flight desktop turn cannot be replaced wholesale.
  useEffect(
    () =>
      window.electronAPI.onConversationsChanged(({ change, stored, partial }) => {
        const revision = stored.revision ?? change.revision;
        if (!partial && revision >= (latestHostConversationsRef.current?.revision ?? 0)) {
          latestHostConversationsRef.current = stored;
        }
        const restoring = restoringScopedConversationsRef.current;
        if (partial && restoring) {
          if (revision >= (restoring.latest?.revision ?? 0)) restoring.latest = stored;
          for (const thread of stored.threads) {
            if (revision >= (restoring.threads.get(thread.id)?.revision ?? 0)) {
              restoring.threads.set(thread.id, { revision, thread });
            }
          }
        }
        setConversationRevision((current) => Math.max(current, revision));
        if (change.kind === 'workspace') {
          const updated = stored.threads.find((thread) => thread.id === change.threadId);
          if (!updated) return;
          const applyBinding = (current: Thread[]) => current.map((thread) => {
            if (thread.id !== updated.id || (thread.revision ?? 0) > (updated.revision ?? 0)) return thread;
            const live = turnFor(turnsRef.current, updated.id);
            return mergeHostThread(thread, updated, live.remote ? null : live.runId);
          });
          setThreads(applyBinding);
          const latest = conversationSnapshotRef.current;
          conversationSnapshotRef.current = { ...latest, revision: Math.max(latest.revision, stored.revision ?? change.revision),
            threads: applyBinding(latest.threads) };
          return;
        }
        if (change.kind === 'import') {
          const known = new Set(conversationSnapshotRef.current.threads.map((thread) => thread.id));
          const imported = new Set((change.importedThreadIds ?? []).filter((id) => !known.has(id)));
          const incomingDrafts = [...imported].flatMap((id) => {
            const draft = stored.drafts?.[id];
            return draft ? [[id, draft] as const] : [];
          });
          const incomingPins = (stored.pinned ?? []).filter((pin) => imported.has(pin.threadId));
          if (incomingDrafts.length) {
            setDrafts((current) => {
              const additions = incomingDrafts.filter(([id]) => !Object.hasOwn(current, id));
              return additions.length ? { ...current, ...Object.fromEntries(additions) } : current;
            });
          }
          if (incomingPins.length) {
            setPinned((current) => {
              const existing = new Set(current.map((pin) => pin.id));
              const additions = incomingPins.filter((pin) => !existing.has(pin.id));
              return additions.length ? [...current, ...additions] : current;
            });
          }
          setThreads((current) => {
            const known = new Set(current.map((thread) => thread.id));
            return [...current, ...stored.threads.filter((thread) => !known.has(thread.id))];
          });
          return;
        }
        if (change.kind === 'delete' && change.threadId) {
          setThreads((current) => current.filter((thread) => thread.id !== change.threadId));
          setPinned((current) => current.filter((pin) => pin.threadId !== change.threadId));
          setActiveThreadId((current) => {
            if (current !== change.threadId) return current;
            return stored.threads[0]?.id ?? current;
          });
          return;
        }
        if (change.kind === 'conflict' && !change.threadId) {
          // A whole-store conflict means something was created on another client after this
          // renderer's checkpoint base. Pull in missing/newer host copies without replacing local
          // drafts or unrelated in-flight desktop state.
          setThreads((current) => {
            const authoritative = new Map(stored.threads.map((thread) => [thread.id, thread]));
            const merged = current.map((thread) => {
              const host = authoritative.get(thread.id);
              return host && (host.revision ?? 0) > (thread.revision ?? 0) ? mergeHostThread(thread, host, null) : thread;
            });
            const known = new Set(current.map((thread) => thread.id));
            for (const thread of stored.threads) {
              if (!known.has(thread.id)) merged.push(thread);
            }
            return merged;
          });
          setPinned(stored.pinned ?? []);
          return;
        }
        if (!change.threadId) return;
        const authoritative = stored.threads.find((thread) => thread.id === change.threadId);
        if (!authoritative) return;
        const currentRevision = conversationSnapshotRef.current.revision;
        setThreads((current) => {
          const index = current.findIndex((thread) => thread.id === authoritative.id);
          if (index < 0) return [authoritative, ...current];
          if (partial && (current[index].revision ?? 0) > (authoritative.revision ?? 0)) return current;
          // The host's copy of a turn being streamed here is only ever as new as the last
          // checkpoint, so it may not replace it. Merging costs nothing on the common path,
          // where nothing is streaming and the host copy is taken whole.
          const live = turnFor(turnsRef.current, authoritative.id);
          const merged = mergeHostThread(current[index], authoritative, live.remote ? null : live.runId);
          return current.map((thread, candidate) => (candidate === index ? merged : thread));
        });
        if (!partial || revision >= currentRevision) setPinned(stored.pinned ?? []);
      }),
    []
  );

  /**
   * Automatic updates may only close this renderer after its state is durable. Editor buffers are
   * never guessed at or silently saved; they keep the update waiting. Conversation state uses a
   * revisioned host merge because a paired device may be writing at the same time, and is
   * explicitly awaited instead of relying on beforeunload.
  */
  useEffect(() => {
    const imageEditorBlockers = () => appRootRef.current?.querySelector('dialog[data-chat-image-editor]')
      ? ['Finish or close the Chat image editor before restarting.'] : [];
    const releaseRestartHold = (requestId: string) => {
      if (restartPreparingRef.current?.requestId !== requestId) return;
      restartPreparingRef.current = null;
      appRootRef.current?.removeAttribute('inert');
      setRestartPreparing(null);
    };
    const stopPreparing = window.electronAPI.onUpdateRestartReleased(({ requestId }) => {
      releaseRestartHold(requestId);
    });
    const stopRequested = window.electronAPI.onUpdateRestartRequested(({ requestId, version }) => {
      void (async () => {
        const acknowledge = async (blockers: string[]) => {
          const accepted = await window.electronAPI.updates.restartPrepared(requestId, blockers);
          // Main can time out or cancel while a local save is still finishing. Its request-scoped
          // release normally arrives first; this covers a rejected/stale acknowledgement too.
          if (!accepted) releaseRestartHold(requestId);
        };
        const dirty = dirtyFilePaths();
        if (dirty.length) {
          await acknowledge(dirty.map((path) => `Unsaved editor buffer: ${path}`));
          return;
        }
        const openImage = imageEditorBlockers();
        if (openImage.length) {
          await acknowledge(openImage);
          return;
        }
        if (!hydratedRef.current) {
          await acknowledge(['Conversation state is still loading.']);
          return;
        }
        if (restartPreparingRef.current && restartPreparingRef.current.requestId !== requestId) {
          await acknowledge(['The window is already preparing another restart request.']);
          return;
        }

        // Freeze synchronously before the first await. This closes the renderer-side half of the
        // final-check race: pointer and keyboard input cannot change drafts, threads, or settings
        // after the snapshot that main is about to trust.
        const preparing = { requestId, version };
        restartPreparingRef.current = preparing;
        appRootRef.current?.setAttribute('inert', '');
        if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        setRestartPreparing(preparing);

        try {
          conversationCheckpointRef.current?.cancel();
          await lastConversationSaveRef.current?.catch(() => undefined);
          const capture = () => {
            const base = liveConversationSnapshot();
            const live = composerRef.current?.currentDraft();
            return withLiveDraft(base, base.activeThreadId, live ?? null);
          };

          // One extra pass absorbs a pending React draft update. With the window inert, a second
          // mismatch means non-input renderer state is still moving and main must wait/retry.
          const base = liveConversationSnapshot();
          const flushedDraft = (await composerRef.current?.flushDraft()) ?? null;
          let snapshot = withLiveDraft(base, base.activeThreadId, flushedDraft);
          let stable = false;
          for (let pass = 0; pass < 2; pass += 1) {
            await window.electronAPI.conversations.save(snapshot);
            const latest = capture();
            if (restartSnapshotFingerprint(latest) === restartSnapshotFingerprint(snapshot)) {
              stable = true;
              break;
            }
            snapshot = latest;
          }
          const [noteBlockers, gameBlockers] = await Promise.all([flushChatNoteDrafts(), flushDoomSaves()]);
          await acknowledge([...noteBlockers, ...gameBlockers, ...flushFormDrafts(), ...flushSecurityReviewDrafts(),
            ...connectionDraftBlockers(), ...imageEditorBlockers(),
            ...(stable ? [] : ['Conversation state continued changing while the window prepared to restart.'])]);
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error);
          await acknowledge([`Could not save conversations before restart: ${message}`]);
        }
      })().catch((error) => {
        // If even the blocker acknowledgement cannot reach main, there will be no guaranteed
        // release event. Never leave the app inert on a broken IPC path.
        releaseRestartHold(requestId);
        console.error('Could not answer the update restart request:', error);
      });
    });
    return () => {
      stopRequested();
      stopPreparing();
      appRootRef.current?.removeAttribute('inert');
    };
  }, [liveConversationSnapshot]);

  useEffect(() => {
    refreshProviders();
  }, [refreshProviders]);

  // A finished download registered on a source changes its model list from the main process side.
  useEffect(() => window.electronAPI.onProvidersChanged(refreshProviders), [refreshProviders]);

  /** Tool calls report progress by call id; each update lands on the message that asked for it. */
  const mergeToolActivity = useCallback((activity: ToolActivity) => {
    if (remoteTurnForRun(turnsRef.current, activity.requestId)) return;
    // Tool anchors are offsets into the answer as it stood when the tool event arrived.
    streamDeltas.flush(activity.requestId);
    setThreads((prev) =>
      prev.map((thread) => {
        if (!thread.messages.some((message) => message.id === activity.requestId)) return thread;

        return {
          ...thread,
          messages: thread.messages.map((message) => {
            if (message.id !== activity.requestId) return message;

            const tools = mergeTranscriptToolActivity(
              message.meta?.tools ?? [],
              activity,
              message.content.length
            );

            return { ...message, meta: { ...(message.meta ?? { createdAt: Date.now() }), tools } };
          }),
        };
      })
    );
  }, [streamDeltas]);

  // Filed under the conversation whose run the report names, so reading another chat while a
  // turn finishes does not leave that turn's window report over the wrong transcript.
  useEffect(() => window.electronAPI.onChatContext((report) => changeTurns((current) => noteContext(current, report))), [changeTurns]);

  useEffect(() => window.electronAPI.onChatNotice?.((notice) => {
    showToast({ ...notice, key: `chat-notice:${notice.id}` });
  }), []);

  // Set in Settings, or filled in by a model that was told a name mid-conversation.
  const refreshPerson = useCallback(() => {
    window.electronAPI.user.get().then(setPerson).catch((error) => console.error('Could not read who you are:', error));
  }, []);
  useEffect(refreshPerson, [refreshPerson]);
  useEffect(() => window.electronAPI.onMemoryChanged(refreshPerson), [refreshPerson]);

  useEffect(() => window.electronAPI.onChatGuidance?.(({ threadId, runId, responseMessageId, guidance }) => {
    setThreads((current) => current.map((thread) => thread.id !== threadId ? thread : {
      ...thread,
      messages: thread.messages.map((message) => message.id !== responseMessageId || message.role !== 'assistant' ? message : {
        ...message,
        meta: {
          createdAt: thread.createdAt,
          ...message.meta,
          typedGuidance: mergeTypedGuidance(message.meta?.typedGuidance ?? [], guidance),
        },
      }),
    }));
    const previous = turnsRef.current[threadId]?.steer;
    changeTurns((current) => reconcileDesktopGuidance(current, threadId, runId, guidance));
    const updated = turnsRef.current[threadId]?.steer;
    if (updated?.delivered && !previous?.delivered) {
      window.setTimeout(() => changeTurns((current) => dropSteer(current, runId, updated)), 1800);
    }
  }), [changeTurns]);

  // Typed notes use the durable receipt above. Spoken guidance has its own identity.
  useEffect(
    () =>
      window.electronAPI.onChatSteered(({ id, note }) => {
        const voice = voiceGuidanceRef.current.get(id);
        if (!voice || voice.remote || voice.entry.text !== note) return;
        finishVoiceGuidance(id, 'delivered', note);
        const guidanceId = voice.entry.id;
        changeTurns((current) => deliverSteer(current, id, note, undefined, guidanceId));
        window.setTimeout(() => changeTurns((current) => dropSteer(current, id, { note, delivered: true, guidanceId })), 1800);
      }),
    [changeTurns, finishVoiceGuidance]
  );

  // A delayed response for the previously selected chat cannot retarget the current composer.
  const refreshWorkspace = useCallback(() => {
    if (!hydrated) return;
    const sequence = ++workspaceRequestRef.current;
    const threadId = activeThreadId;
    // Empty/new chats and changed folder selections must exist durably before resolution.
    const ready = activeThread?.workspaceBinding ? Promise.resolve() : checkpointForCoordination(threadId);
    ready.then(() => window.electronAPI.mcp.workspaceState(threadId))
      .then((state) => {
        if (sequence !== workspaceRequestRef.current || workspaceThreadRef.current !== threadId) return;
        setWorkspaceState({ ...state, threadId });
      })
      .catch((error) => {
        if (sequence !== workspaceRequestRef.current || workspaceThreadRef.current !== threadId) return;
        setWorkspaceState({ threadId, path: activeThread?.workspaceBinding?.path ?? activeThread?.directory ?? '',
          confirmed: false, available: false, reason: error instanceof Error ? error.message : String(error) });
      });
  }, [hydrated, activeThreadId, activeThread?.directory, activeThread?.workspaceBinding?.path,
    activeThread?.workspaceBinding?.confirmed, activeThread?.workspaceBinding?.identity, checkpointForCoordination]);

  const chooseChatWorkspace = useCallback(async () => {
    const threadId = activeThreadId;
    await checkpointForCoordination(threadId);
    if (workspaceThreadRef.current !== threadId) return null;
    const selected = await window.electronAPI.workspace.chooseDirectory(threadId);
    if (!selected || workspaceThreadRef.current !== threadId) return null;
    const state = await window.electronAPI.mcp.workspaceState(threadId);
    if (workspaceThreadRef.current !== threadId) return null;
    setWorkspaceState({ ...state, threadId });
    if (state.available && state.path) recordAchievement('projects.opened');
    return state.path;
  }, [activeThreadId, checkpointForCoordination]);

  const bindChatWorkspace = useCallback(async (path: string) => {
    const threadId = activeThreadId;
    await checkpointForCoordination(threadId);
    if (workspaceThreadRef.current !== threadId) return null;
    await window.electronAPI.workspace.setDirectory(threadId, path);
    const state = await window.electronAPI.mcp.workspaceState(threadId);
    if (workspaceThreadRef.current !== threadId) return null;
    setWorkspaceState({ ...state, threadId });
    if (state.available && state.path) recordAchievement('projects.opened');
    return state.path;
  }, [activeThreadId, checkpointForCoordination]);

  /**
   * Read last session's conversations once, on the way in.
   *
   * Keep empty conversations when someone left a draft, pinned the chat, or confirmed a workspace.
   */
  useEffect(() => {
    let cancelled = false;
    // Ownership and history are separate IPC reads. Do not mark a live phone tool interrupted
    // just because history arrived first, or let a delayed load erase a newer host event.
    Promise.all([
      window.electronAPI.conversations.load(),
      window.electronAPI.chat.remoteTurns().catch((error) => {
        console.error('Could not restore phone turn ownership:', error);
        return null;
      }),
    ])
      .then(([loaded, remote]) => {
        if (cancelled) return;
        if (remote) applyRemoteTurns(remote);
        const newest = latestHostConversationsRef.current;
        let stored = newest && (newest.revision ?? 0) >= (loaded.revision ?? 0) ? newest : loaded;
        const scoped = restoringScopedConversationsRef.current;
        const baseRevision = stored.revision ?? 0;
        if (scoped?.latest && (scoped.latest.revision ?? 0) >= baseRevision) {
          const known = new Set(stored.threads.map((thread) => thread.id));
          const refreshed = [...scoped.threads.values()].filter((entry) => entry.revision >= baseRevision);
          const updates = new Map(refreshed.map(({ thread }) => [thread.id, thread]));
          stored = {
            ...scoped.latest,
            threads: [
              ...refreshed.filter(({ thread }) => !known.has(thread.id)).map(({ thread }) => thread),
              ...stored.threads.map((thread) => updates.get(thread.id) ?? thread),
            ],
          };
        }
        restoringScopedConversationsRef.current = null;
        const storedDrafts = stored.drafts ?? {};
        setConversationRevision((current) => Math.max(current, stored.revision ?? 0));
        const restored = (stored.threads ?? []).map((thread) => ({
          ...thread,
          messages: thread.messages.map((message) => {
            const live = turnFor(turnsRef.current, thread.id);
            if (remoteTurnsRevisionRef.current < 0 || live.remote && live.runId) return message;
            return settleRestoredMessage(message);
          }),
        }));
        const { threads: kept, pinned: keptPins } = restorable(restored, storedDrafts, stored.pinned ?? []);
        if (kept.length) {
          setThreads(kept);
          const chosen = kept.find((thread) => thread.id === stored.activeThreadId) ?? kept[0];
          setActiveThreadId(chosen.id);
        }
        setPinned(keptPins);
        setDrafts(storedDrafts);
      })
      .catch((error) => console.error('Could not read stored conversations:', error))
      .finally(() => {
        if (!cancelled) {
          restoringScopedConversationsRef.current = null;
          setHydrated(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  /**
   * Write them back after a quiet beat, but never let continuous token/tool updates defer the
   * checkpoint forever. The bounded debounce writes at most once per burst during quiet editing
   * and at least every max-wait interval while inference keeps changing the transcript.
   */
  useEffect(() => {
    if (!hydrated || restartPreparingRef.current) return;
    conversationCheckpointRef.current?.schedule();
  }, [hydrated, threads, activeThreadId, pinned, drafts]);

  // A normal reload gets one final best-effort snapshot; a renderer crash still has the bounded
  // periodic checkpoints above, rather than an indefinitely postponed trailing debounce.
  useEffect(() => {
    let flushedForExit = false;
    const flushForExit = () => {
      if (flushedForExit || !hydratedRef.current) return;
      flushedForExit = true;
      conversationCheckpointRef.current?.flush(true);
      void flushChatNoteDrafts();
      void flushDoomSaves();
      flushFormDrafts();
      flushSecurityReviewDrafts();
    };
    window.addEventListener('beforeunload', flushForExit);
    return () => {
      window.removeEventListener('beforeunload', flushForExit);
      flushForExit();
      conversationCheckpointRef.current?.cancel();
    };
  }, []);

  useEffect(() => {
    refreshWorkspace();
  }, [refreshWorkspace]);

  // A keepalive from a source, naming the run it belongs to. Any number of runs can be quiet.
  useEffect(
    () =>
      window.electronAPI.onChatAlive((beat) =>
        changeTurns((current) => noteAlive(current, beat))
      ),
    [changeTurns]
  );

  // A turn is holding for its agents. Which turn is in the event; several can be holding at once.
  useEffect(
    () =>
      window.electronAPI.onChatWaiting(({ id, waiting, at }) =>
        changeTurns((current) => updateStats(current, id, (stats) => ({ ...stats, waitingSince: waiting ? at : 0 })))
      ),
    [changeTurns]
  );

  useEffect(() => {
    const stopActivity = window.electronAPI.onToolActivity(mergeToolActivity);
    const stopApproval = window.electronAPI.onToolApproval((request) =>
      mergeToolActivity({ ...request, status: 'pending', awaitingApproval: true })
    );
    return () => {
      stopActivity();
      stopApproval();
    };
  }, [mergeToolActivity]);

  /**
   * A question is waiting somewhere the person is not looking.
   *
   * The card in the transcript is where a question is answered, and this is only how someone
   * finds out there is one — so it is raised exactly when the card is not already in front of
   * them: another conversation, or this one with the window in the background. Raising it while
   * they are reading the very card it points at would be a notice about something visible.
   *
   * Dismissing it costs nothing, which is the rule `src/api/toasts.ts` sets for every toast: the
   * question is still in the transcript, still waiting, and the turn is still held. This is a
   * pointer to it, never the thing that has to be answered.
   */
  useEffect(() => {
    // askId -> the notice showing it, and the conversation to open for it.
    const raised = new Map<string, { toastId: string; threadId?: string }>();
    const retire = (askId: string) => {
      const entry = raised.get(askId);
      if (!entry) return;
      raised.delete(askId);
      dismissToast(entry.toastId);
    };
    const stopWaiting = window.electronAPI.onQuestionWaiting((question) => {
      const onScreen = question.threadId === conversationSnapshotRef.current.activeThreadId && document.hasFocus();
      if (onScreen || !question.questions.length) return;
      const [first] = question.questions;
      const toastId = showToast({
        tone: 'info',
        title: question.questions.length === 1 ? `Question: ${first.header}` : `${question.questions.length} questions waiting`,
        body: first.question,
        // Stays until it is answered or dismissed. A question does not stop waiting because six
        // seconds passed, and a notice that outlives its own subject is the usual way to miss one.
        timeoutMs: null,
        actions: [{ id: ASK_OPEN_ACTION, label: 'Go to it', primary: true }],
      });
      if (toastId) raised.set(question.askId, { toastId, threadId: question.threadId });
    });
    const stopSettled = window.electronAPI.onQuestionSettled(({ askId }) => retire(askId));
    const stopAction = onToastAction(ASK_OPEN_ACTION, (toast) => {
      for (const [askId, entry] of raised) {
        if (entry.toastId !== toast.id) continue;
        raised.delete(askId);
        if (entry.threadId) setActiveThreadId(entry.threadId);
        return;
      }
    });
    return () => {
      stopWaiting();
      stopSettled();
      stopAction();
    };
  }, [setActiveThreadId]);

  /** Explicit agent previews use the side panel without covering the conversation. */
  useEffect(
    () =>
      window.electronAPI.onPreview((item) => {
        // A turn is allowed to keep working while the user reads another conversation. Do not
        // switch the visible preview to a resource from that background turn.
        if (item.threadId && item.threadId !== conversationSnapshotRef.current.activeThreadId) return;
        setPreviewSelection({ threadId: conversationSnapshotRef.current.activeThreadId, preview: {
          id: item.id,
          kind: item.kind,
          target: item.target,
          title: item.title,
          at: item.at,
          ...(item.workspace ? { workspace: item.workspace } : {}),
        } });
        revealPreview();
      }),
    [revealPreview]
  );

  // The main process destroys a native page before hiding to the tray. Clear the React shell as
  // part of the same transition so showing the window again cannot reveal an empty stale pane.
  useEffect(() => window.electronAPI.onPreviewDismissed(() => setPreviewSelection(null)), []);

  // A preview belongs to the conversation that made it; switching away puts it away.
  useEffect(() => setPreviewSelection(null), [activeThreadId]);

  // Selecting a chat is read-only. Its host-owned binding controls tool startup; selecting it
  // must not reconnect the global MCP servers or retarget other chats, including phone turns.

  useEffect(() => {
    const unsubscribe = window.electronAPI.onStreamData((data) => {
      // Main persists remote text and publishes authoritative snapshots. Appending its raw
      // delta here too would duplicate text when request and response identities happen to match.
      const current = turnsRef.current;
      const receivedAt = Date.now();
      const remote = !!remoteTurnForRun(current, data.id);
      const threadId = threadOf(current, data.id);
      if (!threadId && !remote) return;
      streamDeltas.append(data.id, data.content, receivedAt, threadId, remote);
      if (remote) return;
      // Tool anchors and the final packet need an exact receipt even while
      // React is waiting to paint a burst of tokens.
      const received = receivedResponseRef.current;
      const before = received.get(data.id);
      const response = { content: `${before?.content ?? ''}${data.content}`, chunks: (before?.chunks ?? 0) + 1,
        firstTokenAt: before?.firstTokenAt ?? receivedAt };
      received.set(data.id, response);
    });
    return () => { unsubscribe(); streamDeltas.cancel(); };
  }, [streamDeltas]);

  // Thinking, which is not the answer and so does not enter the thread. Liveness is already
  // covered: every frame of it is an SSE frame, and those drive onChatAlive above.
  useEffect(
    () => window.electronAPI.onReasoning((data) => {
      const turn = remoteTurnForRun(turnsRef.current, data.id);
      if (turn && !turn.runId) return;
      appendReasoning(turn?.remote?.responseMessageId ?? data.id, data.content);
    }),
    [appendReasoning]
  );

  useEffect(() => {
    if (!providers.length) {
      setActiveProviderId('');
      setActiveModelId('');
      return;
    }

    const threadProviderId = activeThread?.providerId;
    const threadModelId = activeThread?.modelId;
    const threadProvider = threadProviderId
      ? providers.find((provider) => provider.id === threadProviderId)
      : undefined;

    const hasActiveProvider = providers.some((provider) => provider.id === activeProviderId);
    const selectedProviderId = threadProvider?.id ?? (hasActiveProvider ? activeProviderId : providers[0].id);

    if (activeProviderId !== selectedProviderId) {
      setActiveProviderId(selectedProviderId);
      return;
    }

    const selectedProvider = providers.find((provider) => provider.id === selectedProviderId);
    // Likewise, do not turn a missing saved model into the provider's first model. The library is
    // the explicit place to repair that choice, and it updates the conversation pin atomically.
    if (threadProvider && threadModelId) {
      if (selectedProvider?.models.some((model) => model.id === threadModelId) && activeModelId !== threadModelId) {
        setActiveModelId(threadModelId);
      }
      return;
    }

    const selectedModelId = selectedProvider?.models.some((model) => model.id === activeModelId)
      ? activeModelId
      : selectedProvider?.models[0]?.id ?? '';
    if (activeModelId !== selectedModelId) {
      setActiveModelId(selectedModelId);
    }
  }, [activeThread?.providerId, activeThread?.modelId, providers, activeModelId, activeProviderId]);

  const handleSubmit = (text: string, attachments: Attachment[], voiceSessionId?: string): boolean => {
    // One turn per conversation. Another conversation already working is not this one's problem
    // — the main process reserves turns the same way, and refuses a second one on this thread.
    if (!hydratedRef.current || !activeThreadId || runOf(turnsRef.current, activeThreadId) || restartPreparingRef.current) return false;
    if (sourceBlockedReason) {
      changeTurns((current) => noteError(current, activeThreadId, sourceBlockedReason));
      return false;
    }

    const selectedProvider = resolvedProvider;
    if (!selectedProvider || !selectedModel) {
      changeTurns((current) =>
        noteError(current, activeThreadId, modelUnavailableReason ?? 'Choose an available source and model to continue.')
      );
      return false;
    }

    const sentAt = Date.now();
    // A new turn starts with the saved selection. An old run's warning or late IPC failure
    // must not label this fresh run's permissions uncertain.
    accessUpdateSequenceRef.current.set(activeThreadId, (accessUpdateSequenceRef.current.get(activeThreadId) ?? 0) + 1);
    setAccessErrors((current) => ({ ...current, [activeThreadId]: '' }));
    const userMessage: Message = {
      id: crypto.randomUUID(),
      role: 'user',
      content: text,
      ...(attachments.length ? { attachments } : {}),
      meta: { createdAt: sentAt, ...(voiceSessionId ? { inputSource: 'voice' } : {}) },
    };
    const previewProblem = hagPreviewSubmissionProblem(selectedProvider.id, selectedModel.id, activeThread?.messages ?? [], userMessage);
    if (previewProblem) {
      changeTurns((current) => noteError(current, activeThreadId, previewProblem));
      return false;
    }

    const assistantMessageId = crypto.randomUUID();
    const assistantPlaceholder: Message = {
      id: assistantMessageId,
      role: 'assistant',
      content: '',
      meta: { createdAt: sentAt, modelId: selectedModel.id, sourceName: selectedProvider.name, chunks: 0 },
    };
    const titleSource = text.trim() || attachments[0]?.name || '';

    // The native recovery owner can replace only these two saved rows. Make
    // them visible to the checkpoint before starting the provider request.
    flushSync(() => setThreads((prev) =>
      prev.map((thread) => {
        if (thread.id !== activeThreadId) return thread;
        const nextMessages = [...thread.messages, userMessage, assistantPlaceholder];
        return {
          ...thread,
          title: titleAfterSend(thread, titleSource),
          providerId: selectedProvider.id,
          modelId: selectedModel.id,
          messages: nextMessages,
        };
      })
    ));

    const requestMessages = conversationRequestMessages(activeThread?.messages ?? [], userMessage);
    const request = {
      messages: requestMessages,
      model: selectedModel.id,
      providerId: selectedProvider.id,
      requestId: assistantMessageId,
      responseMessageId: assistantMessageId,
      // Names the carbon, so a conversation is one file rather than one per turn.
      threadId: activeThreadId,
      ...(voiceSessionId ? { voiceSessionId } : {}),
      // No maxTokens: the main process resolves it from the model's own profile, so a big
      // model is not capped to a small one's ceiling.
      accessMode: access.mode,
      useTools: selectedProvider.id !== HAG_SOURCE_ID,
      ...(thinkingLevel ? { thinkingLevel } : {}),
    };

    // Reserved before the await below, and the ref leads the state, so a second submit into this
    // same conversation in the same tick is refused by the gate above rather than dispatched.
    changeTurns((current) =>
      beginTurn(current, activeThreadId, { runId: assistantMessageId, source: selectedProvider, startedAt: sentAt })
    );
    const dispatch = { cancelled: false };
    pendingDispatchRef.current.set(assistantMessageId, dispatch);
    void (async () => {
      let failed = false;
      try {
        // Host policy needs the explicit folder even for a brand new or newly moved chat.
        if (window.electronAPI.chatCoordination) await checkpointForCoordination(request.threadId);
        if (dispatch.cancelled) return;
        pendingDispatchRef.current.delete(assistantMessageId);
        await window.electronAPI.chat.startStream(request);
      } catch (err) {
        if (dispatch.cancelled || stoppedRunsRef.current.has(assistantMessageId) ||
          runOf(turnsRef.current, activeThreadId) !== assistantMessageId ||
          !conversationSnapshotRef.current.threads.find((thread) => thread.id === activeThreadId)
            ?.messages.some((message) => message.id === assistantMessageId)) return;
        failed = true;
        console.error('Stream failed:', err);
        const diagnostic = operationalError(err instanceof Error ? err.message : String(err), Date.now());
        showToast({ tone: 'danger', title: 'Could not finish response', body: diagnostic.message,
          key: `chat-notice:${assistantMessageId}` });
        setThreads((prev) => prev.map((thread) => {
          if (thread.id !== activeThreadId) return thread;
          const messages = thread.messages.map((message) => message.id === assistantMessageId ? {
            ...message, meta: { ...assistantPlaceholder.meta!, ...message.meta, operationalError: diagnostic, failed: true },
          } : message);
          return { ...thread, messages };
        }));
      } finally {
        pendingDispatchRef.current.delete(assistantMessageId);
        streamDeltas.flush(assistantMessageId);
        finishVoiceGuidance(assistantMessageId, 'undelivered');
        const steer = turnFor(turnsRef.current, activeThreadId).steer;
        if (steer?.runId === assistantMessageId && !steer.delivered) {
          restoreSteerDraft(activeThreadId, assistantMessageId, steer.note);
        }
        const finishedAt = Date.now();
        // A response owns its conversation's controls until it settles. `endTurn` matches on the
        // run, so an older completion unwinding late cannot release the run that replaced it.
        changeTurns((current) => endTurn(current, assistantMessageId, { failed, finishedAt }));
        // The thinking itself stays out of the thread; how much of it there was does not, or a
        // turn that spent twelve minutes deliberating reads afterwards as twelve minutes of
        // nothing. See MessageMeta.reasoningTokens.
        const thought = estimateReasoningTokens(takeReasoning(assistantMessageId));
        // A final packet can settle before React applies its queued content update.
        const response = receivedResponseRef.current.get(assistantMessageId);
        receivedResponseRef.current.delete(assistantMessageId);
        flushSync(() => setThreads((prev) =>
          prev.map((thread) =>
            thread.messages.some((message) => message.id === assistantMessageId)
              ? {
                  ...thread,
                  messages: thread.messages.map((message) =>
                    message.id === assistantMessageId && message.meta
                      ? {
                          ...message,
                          content: response?.content ?? message.content,
                          meta: {
                            ...message.meta,
                            finishedAt,
                            failed,
                            ...(response ? { firstTokenAt: response.firstTokenAt, chunks: response.chunks } : {}),
                            ...(thought > 0 ? { reasoningTokens: thought } : {}),
                          },
                        }
                      : message
                  ),
                }
              : thread
          )
        ));
        conversationCheckpointRef.current?.flush(true);
        // Said out loud, for the case where the window is not the thing being looked at. What is
        // announced, and whether anything is, is settled in the main process.
        const snapshot = conversationSnapshotRef.current;
        const stopped = stoppedRunsRef.current.delete(assistantMessageId);
        if (!failed && !stopped && !dispatch.cancelled && snapshot.activeThreadId === activeThreadId) {
          const reply = snapshot.threads.find(thread => thread.id === activeThreadId)
            ?.messages.find(message => message.id === assistantMessageId && message.role === 'assistant');
          if (reply && !reply.meta?.failed) chatOutputs.emit('reply', activeThreadId, reply.content);
        }
        void announceFinishedTurn({
          threadId: activeThreadId,
          title: snapshot.threads.find((thread) => thread.id === activeThreadId)?.title ?? '',
          failed,
          stopped,
          elapsedMs: finishedAt - sentAt,
          onScreen: pageRef.current === 'chat' && snapshot.activeThreadId === activeThreadId,
        });
      }
    })();

    return true;
  };

  const openVoice = useCallback(() => { setVoiceOpen(true); setPage('chat'); }, []);
  useEffect(() => onAvatarVoiceCommand((command) => {
    if (command === 'voice-open' && hydratedRef.current && !restartPreparingRef.current) openVoice();
  }), [openVoice]);

  const appendVoiceDraft = (threadId: string, text: string) => {
    const snapshot = conversationSnapshotRef.current;
    if (!snapshot.threads.some((thread) => thread.id === threadId)) return;
    const composer = snapshot.activeThreadId === threadId ? composerRef.current : null;
    if (composer) {
      composer.setText([composer.currentDraft().text, text].filter(Boolean).join('\n\n'));
      return;
    }
    queueMicrotask(() => setDrafts((current) => {
      if (!conversationSnapshotRef.current.threads.some((thread) => thread.id === threadId)) return current;
      const existing = current[threadId] ?? { text: '', attachments: [] };
      return { ...current, [threadId]: { ...existing, text: [existing.text, text].filter(Boolean).join('\n\n') } };
    }));
  };

  const handleVoiceTranscript = async (text: string, sessionId: string, sessionCurrent: () => boolean) => {
    const spoken = text.trim();
    if (!spoken) return 'The transcription service returned no speech.';
    const scopeCurrent = () => sessionCurrent() && hydratedRef.current && !restartPreparingRef.current
      && pageRef.current === 'chat' && conversationSnapshotRef.current.activeThreadId === activeThreadId;
    if (scopeCurrent()) {
      const { runId, remote, steer } = turnFor(turnsRef.current, activeThreadId);
      if (runId && (!steer || steer.delivered) && spoken.length <= 12_000) {
        const id = crypto.randomUUID().replaceAll('-', '');
        const responseId = remote?.responseMessageId ?? runId;
        const currentMessage = conversationSnapshotRef.current.threads.find((thread) => thread.id === activeThreadId)
          ?.messages.find((message) => message.id === responseId);
        const contentOffset = receivedResponseRef.current.get(responseId)?.content.length ?? currentMessage?.content.length ?? 0;
        const receipt = { threadId: activeThreadId, responseId, accepted: false, remote: !!remote,
          entry: { id, text: spoken, at: Date.now(), contentOffset, status: 'queued' as const } };
        voiceGuidanceRef.current.set(runId, receipt);
        const paired = remote ? { threadId: activeThreadId, responseMessageId: responseId, noteId: id } : undefined;
        changeTurns((current) => queueSteer(current, runId, spoken, paired?.noteId, remote ? undefined : id));
        const pending = turnFor(turnsRef.current, activeThreadId).steer;
        if (await guideLocalChat(runId, sessionId, spoken, id, paired).catch(() => false)) {
          receipt.accepted = true;
          saveVoiceGuidance(runId);
          return 'Voice guidance queued for this reply.';
        }
        if (voiceGuidanceRef.current.get(runId) === receipt) voiceGuidanceRef.current.delete(runId);
        if (pending) changeTurns((current) => dropSteer(current, runId, pending));
      }
      if (scopeCurrent() && !runOf(turnsRef.current, activeThreadId) && handleSubmit(spoken, [], sessionId)) {
        return 'Voice message sent.';
      }
    }
    if (scopeCurrent()) return null;
    appendVoiceDraft(activeThreadId, spoken);
    return 'Voice transcript kept as a draft.';
  };

  /**
   * Renames a conversation. The title is otherwise derived from the first message, which is a
   * reasonable guess and a poor name once the conversation has gone somewhere else.
   */
  const handleRenameThread = (threadId: string, title: string) => {
    setThreads((prev) => prev.map((thread) => (thread.id === threadId ? { ...thread, title } : thread)));
  };

  /** Queues a note for this conversation's turn, to land when its model is between things. */
  const handleSteer = (text: string) => {
    const threadId = activeThreadId;
    if (!threadId) return;
    const { runId, remote, steer } = turnFor(turnsRef.current, threadId);
    // An identical submission is already queued and will emit no second receipt.
    if (!remote && steer && !steer.delivered && steer.note === text && !voiceGuidanceRef.current.has(steer.runId)) return;
    // The turn can finish between the keystroke and its submission.
    if (!runId) {
      if (!handleSubmit(text, [])) queueMicrotask(() => restoreSteerDraft(threadId, null, text));
      return;
    }
    const paired = remote ? { threadId, responseMessageId: remote.responseMessageId,
      noteId: crypto.randomUUID().replaceAll('-', '') } : undefined;
    changeTurns((current) => queueSteer(current, runId, text, paired?.noteId));
    const pending = turnFor(turnsRef.current, threadId).steer;
    const restoreUnsentSteer = () => {
      if (!pending || turnFor(turnsRef.current, threadId).steer !== pending) return;
      changeTurns((current) => dropSteer(current, runId, pending));
      restoreSteerDraft(threadId, runId, text);
    };
    void window.electronAPI.chat.steer(runId, text, false, paired).then((queued) => {
      if (queued) finishVoiceGuidance(runId, 'undelivered');
      else restoreUnsentSteer();
    }).catch((error) => {
      restoreUnsentSteer();
      showToast({ tone: 'danger', title: 'Could not queue steering note',
        body: error instanceof Error ? error.message : String(error), key: 'chat-steering' });
    });
  };

  const handleSteerNow = () => {
    const threadId = activeThreadId;
    const pending = visibleSteer;
    if (!pending || pending.delivered || !threadId || !steerTarget) return;
    void window.electronAPI.chat.steer(pending.runId, pending.note, true, steerTarget).then((queued) => {
      if (!queued) showToast({ tone: 'info', title: 'Steering note changed',
        body: 'Review the current note and try again.', key: 'chat-steering' });
    }).catch((error) => {
      showToast({ tone: 'danger', title: 'Could not interrupt for steering',
        body: error instanceof Error ? error.message : String(error), key: 'chat-steering' });
    });
  };

  const handleCancelSteer = (editing: boolean) => {
    const threadId = activeThreadId;
    const pending = visibleSteer;
    if (!pending || pending.delivered || !threadId || !steerTarget) return;
    void window.electronAPI.chat.unsteer(pending.runId, steerTarget).then((cancelled) => {
      if (!cancelled) {
        showToast({ tone: 'info', title: 'Could not cancel this note',
          body: 'Check the current note before trying again.', key: 'steer-cancel' });
        return;
      }
      finishVoiceGuidance(pending.runId, 'undelivered', pending.note);
      changeTurns((current) => dropSteer(current, pending.runId, pending));
      if (editing) restoreSteerDraft(threadId, pending.runId, pending.note, true);
    }).catch((error) => showToast({ tone: 'danger', title: 'Could not cancel steering',
      body: error instanceof Error ? error.message : String(error), key: 'steer-cancel' }));
  };

  /** Stops this conversation's turn. What it wrote stays; the main process closes the stream. */
  const stopChatTurn = (threadId: string | null) => {
    const { runId, remote, steer } = turnFor(turnsRef.current, threadId);
    if (!threadId || !runId) return;
    // Before either path below settles the turn, so its `finally` sees that this was deliberate.
    stoppedRunsRef.current.add(runId);
    const pending = pendingDispatchRef.current.get(runId);
    if (pending) {
      pending.cancelled = true;
      if (steer && !steer.delivered) restoreSteerDraft(threadId, runId, steer.note);
      changeTurns((current) => endTurn(current, runId, { failed: false, finishedAt: Date.now() }));
      return;
    }
    window.electronAPI.chat.cancel(runId, remote ? {
      threadId, responseMessageId: remote.responseMessageId,
    } : undefined).catch(console.error);
  };
  const handleStopTurn = () => stopChatTurn(activeThreadId);

  const openRecovery = () => {
    if (!activeThread?.messages.length || restartPreparingRef.current) return;
    const turn = turnFor(turnsRef.current, activeThread.id);
    const responseId = turn.remote?.responseMessageId ?? turn.runId;
    const folder = currentWorkspaceState?.confirmed && currentWorkspaceState.available &&
      currentWorkspaceState.path === workspace && currentWorkspaceState.identity
      ? { path: currentWorkspaceState.path, identity: currentWorkspaceState.identity } : null;
    setRecovery({
      thread: { ...activeThread, messages: activeThread.messages.filter((message) => message.id !== responseId) },
      runId: turn.runId,
      folder,
    });
  };

  const createRecoveryChat = (options: RecoverChatOptions) => {
    if (!recovery || restartPreparingRef.current) return;
    const { thread, runId, folder } = recovery;
    const next: Thread = {
      ...createNewThread(sidebarProjectForThread(sidebarWorkspace.state, thread),
        thread.providerId ?? activeProviderId, thread.modelId ?? activeModelId),
      title: options.title,
      messages: options.throughMessageId ? prepareRecoveryHistory(thread.messages, options.throughMessageId) : [],
      accessMode: thread.accessMode === 'read' ? 'read' : 'ask',
      ...(options.pin ? { pinnedAt: Date.now() } : {}),
    };
    if (options.stopOriginal && runId && runOf(turnsRef.current, thread.id) === runId) stopChatTurn(thread.id);
    flushSync(() => {
      setThreads((previous) => [next, ...previous]);
      setActiveThreadId(next.id);
      setOpenSubagentId(null);
      setPage('chat');
      setRecovery(null);
    });
    requestAnimationFrame(() => composerRef.current?.focus());
    if (folder) {
      // The host must bind the approved folder afresh. Renderer saves cannot copy a workspace grant.
      void checkpointForCoordination(next.id).then(async () => {
        const original = await window.electronAPI.mcp.workspaceState(thread.id);
        if (!original.confirmed || !original.available || original.path !== folder.path || original.identity !== folder.identity) {
          throw new Error('The original chat’s working folder changed.');
        }
        const recovered = conversationSnapshotRef.current.threads.find((candidate) => candidate.id === next.id);
        if (recovered && !recovered.directory) await window.electronAPI.workspace.setDirectory(next.id, folder.path);
      }).catch((error) => showToast({ tone: 'warning', title: 'Could not reuse the original chat’s folder',
        body: error instanceof Error ? error.message : String(error), key: `recover-folder:${next.id}` }));
    }
  };

  const handleNewThread = () => {
    const next = createNewThread(newChatProjectId, activeProviderId, activeModelId);
    setThreads((prev) => [next, ...prev]);
    setActiveThreadId(next.id);
    setPage('chat');
    // Two empty conversations look identical, so opening one has to put the cursor where the
    // typing goes. Deferred a frame: the composer may have just been mounted by setPage.
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  /*
    The desktop hotkeys, and which of them this shell is entitled to.

    They are bound in the capture phase and stop propagation, so whatever they claim, no other
    handler ever sees. Under Lambda three of the four claimed chords that point at chrome Lambda
    does not draw: Mod+K focused a sidebar search box that is not on the page, Mod+B toggled a
    sidebar that does not exist, and Mod+, opened the legacy settings page over a surface with
    settings of its own. Worse, all three are chords Lambda publishes in its own keymap -- so the
    palette's documented shortcut silently did nothing, which reads as a broken keymap rather
    than as two layers disagreeing.

    An action that is left out is skipped by the loop, and the press carries on to the surface.
    `newChat` stays in both, because a new conversation is the application's, not the shell's.
  */
  useDesktopHotkeys(recovery || imageEditorOpen ? {} : {
    newChat: handleNewThread,
    searchChats: lambdaSurface ? undefined : () => {
      setSidebarOpen(true);
      if (page === 'environment') setPage('chat');
      requestAnimationFrame(() => document.querySelector<HTMLInputElement>('[data-chat-search]')?.focus());
    },
    settings: lambdaSurface ? undefined : () => openSettings(),
    toggleSidebar: lambdaSurface ? undefined : () => setSidebarOpen((visible) => !visible),
  });

  // A review or skill action drafts its own message; it never overwrites an existing draft or sends.
  // Prompt Studio may also name the chat, pin it, and file it under a chosen project.
  const composeNewDraft = (text: string, readOnly = false, attachments: Attachment[] = [], options: NewChatOptions = {}) => {
    const next = {
      ...createNewThread(options.projectId ?? newChatProjectId, activeProviderId, activeModelId),
      ...(options.title?.trim() ? { title: options.title.trim().slice(0, 240) } : {}),
      ...(options.pinned ? { pinnedAt: Date.now() } : {}),
      directory: workspaceConfirmed ? workspace : null,
      accessMode: readOnly ? 'read' as const : access.mode,
    };
    setThreads((previous) => [next, ...previous]);
    setDrafts((previous) => ({ ...previous, [next.id]: { text, attachments } }));
    setActiveThreadId(next.id);
    setPage('chat');
    requestAnimationFrame(() => composerRef.current?.focus());
  };

  const handleSelectModel = (providerId: string, modelId: string, workloadId?: string, alreadySelected = false) => {
    setActiveProviderId(providerId);
    setActiveModelId(modelId);
    // A bare model selection clears any launched workload, so the model's default applies
    // rather than a workload left over from a different launch.
    if (!alreadySelected) saveModelChoice(providerId, modelId, workloadId);
    changeTurns((current) => noteError(current, activeThreadId, ''));
    // The open conversation follows the picker, so its next message uses this model.
    setThreads((prev) =>
      prev.map((thread) => (thread.id === activeThreadId ? { ...thread, providerId, modelId } : thread))
    );
  };

  const handleSelectProvider = (providerId: string) => {
    const provider = providers.find((candidate) => candidate.id === providerId);
    if (!provider) return;
    handleSelectModel(providerId, provider.models[0]?.id ?? '');
  };

  const handleChangeViewMode = (mode: ViewMode) => {
    setViewMode(mode);
    try {
      localStorage.setItem(VIEW_MODE_KEY, mode);
    } catch {
      // Storage unavailable: the choice lasts for this session only.
    }
  };

  const handleSelectThread = (threadId: string) => {
    const thread = threads.find((candidate) => candidate.id === threadId);
    if (!thread) return;
    setActiveProjectId((current) => current === ALL_CHATS_PROJECT || sidebarDescendants(sidebarWorkspace.state, current).has(sidebarProjectForThread(sidebarWorkspace.state, thread)) ? current : sidebarProjectForThread(sidebarWorkspace.state, thread));
    setActiveThreadId(threadId);
    setOpenSubagentId(null);
    setPage('chat');
  };

  const handleTogglePanel = () => {
    setPanelOpen((open) => {
      try {
        localStorage.setItem(PANEL_KEY, open ? 'closed' : 'open');
      } catch {
        // Storage unavailable: the choice lasts for this session only.
      }
      return !open;
    });
    setOpenSubagentId(null);
  };

  // How much room the conversation has decides whether the panel fits beside it.
  useEffect(() => {
    if (!conversationArea || typeof ResizeObserver === 'undefined') return;
    setConversationWidth(conversationArea.getBoundingClientRect().width);
    const observer = new ResizeObserver(([entry]) => setConversationWidth(entry.contentRect.width));
    observer.observe(conversationArea);
    return () => observer.disconnect();
  }, [conversationArea]);

  const handleSelectProject = (projectId: string) => {
    setActiveProjectId(projectId);
    setPage('chat');
    const scope = sidebarDescendants(sidebarWorkspace.state, projectId);
    const contains = (thread: Thread) => projectId === ALL_CHATS_PROJECT || scope.has(sidebarProjectForThread(sidebarWorkspace.state, thread));
    if (activeThread && contains(activeThread)) return;
    const latest = threads.filter(contains).sort((a, b) => b.createdAt - a.createdAt)[0];
    if (latest) { setActiveThreadId(latest.id); setOpenSubagentId(null); return; }
    const destination = sidebarWorkspace.state.projects.some((project) => project.id === projectId) ? projectId : UNGROUPED_PROJECT;
    const next = createNewThread(destination, activeProviderId, activeModelId);
    setThreads((previous) => [next, ...previous]);
    setActiveThreadId(next.id);
    setOpenSubagentId(null);
  };

  /**
   * Deleting takes the conversation and anything pinned out of it. The active conversation is
   * replaced rather than left empty — with the most recent one in the same project, or a fresh
   * one, because the chat view always has a thread.
   */
  const handleConfirmDelete = async () => {
    const doomed = pendingDelete;
    setPendingDelete(null);
    if (!doomed) return;
    if (runOf(turnsRef.current, doomed.id)) {
      // Keep the row which owns the stream and its approval controls alive. Deleting it while
      // main is still executing would make later text and tool events invisible. Another
      // conversation's turn is no obstacle: this asks only about the one being deleted.
      setActiveThreadId(doomed.id);
      setActiveProjectId(sidebarProjectForThread(sidebarWorkspace.state, doomed));
      changeTurns((current) => noteError(current, doomed.id, 'Stop the active turn before deleting this conversation.'));
      setPage('chat');
      return;
    }

    // This cannot wait for the 400 ms conversation-save debounce: a just-created thread may not
    // exist in the previous disk snapshot, so diff-based cleanup alone cannot see its deletion.
    try {
      await window.electronAPI.conversations.removeTranscript(doomed.id);
    } catch (error) {
      // Main owns the authoritative live-turn check. This also covers a replacement renderer,
      // which cannot reconstruct the response id belonging to the page that just reloaded.
      setActiveThreadId(doomed.id);
      setActiveProjectId(sidebarProjectForThread(sidebarWorkspace.state, doomed));
      changeTurns((current) =>
        noteError(current, doomed.id, error instanceof Error ? error.message : 'Stop the active turn before deleting this conversation.')
      );
      setPage('chat');
      return;
    }

    changeTurns((current) => forgetTurn(current, doomed.id));
    setPinned((prev) => prev.filter((entry) => entry.threadId !== doomed.id));
    setThreads((prev) => {
      const remaining = prev.filter((thread) => thread.id !== doomed.id);
      if (doomed.id !== activeThreadId) return remaining;

      const successor = remaining
        .filter((thread) => sidebarProjectForThread(sidebarWorkspace.state, thread) === sidebarProjectForThread(sidebarWorkspace.state, doomed))
        .sort((a, b) => b.createdAt - a.createdAt)[0];
      if (successor) {
        setActiveThreadId(successor.id);
        return remaining;
      }

      const replacement = createNewThread(sidebarProjectForThread(sidebarWorkspace.state, doomed), activeProviderId, activeModelId);
      setActiveThreadId(replacement.id);
      return [replacement, ...remaining];
    });
  };

  const handleUnpin = (entryId: string) => {
    setPinned((prev) => prev.filter((entry) => entry.id !== entryId));
  };

  /**
   * Pins or unpins a whole conversation. It is a flag on the thread, so it is saved with the
   * thread, goes when the thread goes, and leaves the thread's pinned messages alone either way.
   */
  const handlePinThread = (threadId: string, pin: boolean) => {
    setThreads((prev) => (pin ? pinThread(prev, threadId, Date.now()) : unpinThread(prev, threadId)));
  };

  const pinnableThreadId = activeThread?.id;
  const pinSourceName = resolvedProvider?.name ?? 'Unknown source';
  const handleTogglePin = useCallback((message: Message) => {
    if (!pinnableThreadId) return;
    const existing = pinned.find((entry) => entry.threadId === pinnableThreadId && entry.messageId === message.id);
    if (existing) {
      setPinned((previous) => previous.filter((entry) => entry.id !== existing.id));
      return;
    }

    const entry: PinnedConversation = {
      id: crypto.randomUUID(),
      threadId: pinnableThreadId,
      messageId: message.id,
      snippet: (message.content || (message.attachments ?? []).map((file) => file.name).join(', ')).slice(0, 120),
      sourceName: pinSourceName,
      createdAt: Date.now(),
    };
    setPinned((prev) => [entry, ...prev]);
  }, [pinnableThreadId, pinned, pinSourceName]);

  const handleOpenPinned = (entry: PinnedConversation) => {
    const thread = threads.find((candidate) => candidate.id === entry.threadId);
    if (!thread) return;
    handleSelectThread(thread.id);
  };

  /**
   * Records a draft against the conversation it was typed into.
   *
   * Stable, and it returns the previous state untouched when nothing changed. Neither is a
   * nicety: an inline handler gets a new identity on every render, which restarted the
   * composer's debounce before it could ever fire, and a fresh drafts object every 250ms
   * restarted the save timer just as often — so nothing was written at all.
   *
   * The thread id comes from the composer rather than from state here, because at the moment a
   * draft is flushed on the way out, the active conversation is already the next one.
   */
  /**
   * The offer to learn the current project, and what its two answers do.
   *
   * Asked once the memory state is known rather than on mount, because "has this project any
   * notes" is the whole question and the answer arrives over IPC. Re-asked when memory changes,
   * so recording the first note retires the offer rather than leaving it on screen.
   *
   * `Learn this project` fills the composer and focuses it; it deliberately does not send. On
   * this box a dense 123B holds the only slot for minutes, and that is not something a
   * dismissible notice should start on its own.
   */
  useEffect(() => {
    const dispose = [
      onToastAction(LEARN_PROJECT_ACTION, () => {
        void window.electronAPI.memory.state().then((state) => {
          composerRef.current?.setText(learnProjectPrompt(state.current));
          composerRef.current?.focus();
        }).catch(() => undefined);
      }),
      onToastAction(DECLINE_PROJECT_ACTION, () => {
        void window.electronAPI.memory.state()
          .then((state) => declineProject(state.current))
          .catch(() => undefined);
      }),
    ];
    const check = () => {
      void window.electronAPI.memory.state().then((state) => offerProjectLearning({
        current: state.current,
        notes: state.project.notes.length,
        instructions: state.project.instructions.length,
        memoryEnabled: state.settings.enabled,
      // A project whose knowledge cannot be read is not a project to nag about.
      })).catch(() => undefined);
    };
    check();
    const unsubscribe = window.electronAPI.onMemoryChanged(check);
    return () => { for (const off of dispose) off(); unsubscribe(); };
  }, []);

  /**
   * Main brings the window forward on activation and supplies the saved destination.
   */
  useEffect(() => {
    if (!hydrated) return;
    return window.electronAPI.notifications.onActivate((target) => {
      if ('impulseId' in target) {
        openSettings({ section: 'general', detail: 'impulse', impulseDecision: target.impulseId });
        return;
      }
      if ('taskId' in target) {
        openSurfacePage('scheduled');
        void agentActions.reload().then(() => agentActions.openSession(target.taskId));
        return;
      }
      if (!conversationSnapshotRef.current.threads.some((thread) => thread.id === target.threadId)) return;
      setActiveThreadId(target.threadId);
      setPage('chat');
    });
  }, [hydrated, openSettings]);

  const handleDraftChange = useCallback((threadId: string, draft: Draft) => {
    setDrafts((prev) => {
      const existing = prev[threadId];
      if (!draft.text && draft.attachments.length === 0) {
        if (!existing) return prev;
        const { [threadId]: _removed, ...rest } = prev;
        return rest;
      }
      if (existing && existing.text === draft.text && existing.attachments === draft.attachments) return prev;
      return { ...prev, [threadId]: draft };
    });
  }, []);

  const handleLateAttachments = useCallback((threadId: string, attachments: Attachment[]) => {
    const snapshot = conversationSnapshotRef.current;
    if (!snapshot.threads.some((thread) => thread.id === threadId)) return;
    const composer = pageRef.current === 'chat' && snapshot.activeThreadId === threadId ? composerRef.current : null;
    if (composer) {
      composer.appendAttachments(attachments);
      return;
    }
    setDrafts((current) => {
      const draft = current[threadId] ?? { text: '', attachments: [] };
      return { ...current, [threadId]: { ...draft, attachments: [...draft.attachments, ...attachments] } };
    });
  }, []);

  const emptyState = !activeThread || activeThread.messages.length === 0;
  const panelFits = conversationWidth >= PANEL_MIN_AREA;
  const compactPanel = lambdaSurface && !panelFits;
  const panelAvailable = viewMode === 'transcript' && !emptyState;
  const panelShown = panelAvailable && (compactPanel ? compactPanelOpen : panelOpen && panelFits);
  const panelWidth = compactPanel ? Math.min(256, Math.max(0, conversationWidth - PANEL_GUTTER))
    : conversationWidth >= 1000 ? 280 : 256;
  const sheetWidth = conversationWidth >= 1100 ? 420 : 360;
  const sheetBeside = conversationWidth - sheetWidth - PANEL_GUTTER >= MIN_COLUMN_BESIDE_RUN;
  // The transcript makes room for whatever floats beside it, unless that would crush it; then a
  // run someone opened lies over the transcript until it is closed.
  const insetRight = !panelShown || compactPanel
    ? 0
    : openSubagentId && sheetBeside
      ? sheetWidth + PANEL_GUTTER
      : panelWidth + PANEL_GUTTER;
  const openSubagent = openSubagentId && activeThread
    ? conversationSubagents(activeThread.messages).find((entry) => entry.taskId === openSubagentId) ?? null
    : null;
  const waitingOnAgents = activeThreadIsStreaming && activeTurn.stats.waitingSince > 0;
  const showSubagent = useCallback((taskId: string) => {
    setOpenSubagentId(taskId);
  }, []);
  const showPreview = useCallback((preview: { kind: 'image' | 'page'; target: string; title: string; workspace?: string }) => {
    // A screenshot commonly overwrites the same path. Give each explicit open a new identity so
    // clicking it again fetches the new pixels instead of preserving an older component state.
    setPreviewSelection({ threadId: activeThreadId, preview: { id: crypto.randomUUID(), at: Date.now(), ...preview } });
    revealPreview();
  }, [activeThreadId, revealPreview]);
  const previewItems = useMemo(() => conversationPreviews(activeThread?.messages ?? []), [activeThread?.messages]);
  const showHagWelcome = setupResolved && hydrated && !!hagExperimental.state?.showWelcome
    && !showSetup && !pendingDelete && !recovery && !imageEditorOpen && !restartPreparing && !sourceLoading
    && !dictationActive && !Object.values(turns).some((turn) => turn.runId !== null);
  const previewPanel = useMemo(() => ({
    conversationId: activeThreadId,
    selected: openPreview,
    previews: previewItems,
    workspace,
    onSelect: (preview: ConversationPreview) => setPreviewSelection({ threadId: activeThreadId, preview }),
    onClear: () => setPreviewSelection(null),
    suspended: !!restartPreparing || !!pendingDelete || !!recovery || imageEditorOpen || showSetup || showHagWelcome,
  }), [activeThreadId, openPreview, previewItems, activeThread?.directory, workspace, restartPreparing, pendingDelete, recovery, imageEditorOpen, showSetup, showHagWelcome]);
  const setImageEditorOpen = useCallback((open: boolean) => {
    setImageEditorThread((current) => open ? activeThreadId : current === activeThreadId ? null : current);
  }, [activeThreadId]);
  const addImageDraft = useCallback((attachment: Attachment, comment?: string) => {
    const composer = composerRef.current;
    if (pageRef.current !== 'chat' || conversationSnapshotRef.current.activeThreadId !== activeThreadId ||
        restartPreparingRef.current || !attachment.imageAssetId || !composer || resolvedProvider?.id === HAG_SOURCE_ID) return false;
    composer.appendAttachments([attachment], comment);
    requestAnimationFrame(() => {
      if (pageRef.current === 'chat' && conversationSnapshotRef.current.activeThreadId === activeThreadId) {
        composerRef.current?.focus();
      }
    });
    return true;
  }, [activeThreadId, resolvedProvider?.id]);
  const conversationUi = useMemo(
    () => ({
      assistantName: assistant.name,
      savedThread: activeThread?.revision ? { id: activeThread.id, revision: activeThread.revision } : undefined,
      openSubagent: showSubagent,
      openPreview: showPreview,
      addImageDraft: resolvedProvider?.id === HAG_SOURCE_ID ? undefined : addImageDraft,
      setImageEditorOpen,
      waitingOnAgents,
      activeWorkspace: workspace,
      reasoning: readReasoning,
      importedHistory: !!activeThread?.importedFrom,
    }),
    [assistant.name, showPreview, showSubagent, addImageDraft, setImageEditorOpen, resolvedProvider?.id, waitingOnAgents,
      activeThread?.directory, activeThread?.id, activeThread?.importedFrom, activeThread?.revision, workspace, readReasoning]
  );

  const visibleMessages = useMemo(
    () => (activeThread?.messages ?? []).map(separateOperationalError).filter((message) =>
      !isOperationalPlaceholder(message) || !!message.meta?.tools?.length || !!message.attachments?.length
      || !!message.meta?.voiceGuidance?.length || !!message.meta?.typedGuidance?.length),
    [activeThread?.messages],
  );
  const editMessage = useCallback((message: Message) => composerRef.current?.setText(message.content), []);
  const renderConversation = (threadId: string) => {
    const shared = { messages: visibleMessages, isStreaming: activeThreadIsStreaming, pinnedMessageIds };
    switch (viewMode) {
      case 'atlas':
        return <AtlasView key={threadId} {...shared} onTogglePin={handleTogglePin} />;
      case 'research':
        return <ResearchView key={threadId} {...shared} />;
      case 'code':
        return <CodeView key={threadId} messages={visibleMessages} />;
      case 'flow':
        return <FlowView key={threadId} {...shared} onTogglePin={handleTogglePin} />;
      default:
        return (
          <ChatHistory
            key={threadId}
            {...shared}
            onTogglePin={handleTogglePin}
            onEditMessage={editMessage}
            insetRight={insetRight}
          />
        );
    }
  };

  /*
    The composer, built once and placed by whichever interface is running. Hoisting it rather
    than duplicating its props is the whole point of the bridge: there is one way to send a
    message, and a change to it cannot land in one shell and miss the other.
  */
  /*
    The two things that live with the composer rather than in it: a steer waiting to be delivered
    to a running turn, and the voice panel. They are defined here, beside the composer, because
    both shells need them and the surface that was handed only the composer could neither steer a
    turn in flight nor speak -- two controls that exist, are reachable by keyboard, and had
    nowhere to appear.
  */
  const steerElement = visibleSteer ? (
    <div className="px-4">
      <fieldset className="mx-auto min-w-0 w-full max-w-3xl disabled:opacity-60" disabled={!steerTarget && !visibleSteer.delivered}>
        <PendingSteer
          note={visibleSteer.note}
          delivered={visibleSteer.delivered}
          onEdit={() => handleCancelSteer(true)}
          onCancel={() => handleCancelSteer(false)}
          onSteerNow={handleSteerNow}
        />
      </fieldset>
    </div>
  ) : null;

  const voiceElement = voiceOpen ? (
    <div className="mx-auto max-h-[48vh] w-full max-w-3xl shrink-0 overflow-y-auto px-4 pb-2">
      <LocalDictationPanel key={activeThreadId} threadId={activeThreadId}
        messages={activeThread?.messages ?? []} streamingId={activeTurn.remote?.responseMessageId ?? activeTurn.runId}
        onActive={setDictationActive} onClose={() => setVoiceOpen(false)}
        onSettings={() => openSettings({ section: 'voice' })}
        onTranscript={(text) => appendVoiceDraft(activeThreadId, text)}
        onConversationTranscript={handleVoiceTranscript} />
    </div>
  ) : null;

  /*
    The conversation tree: the application's own, with its projects.

    Lambda's conversation list is a reinterpretation -- search, pins, groups, and the three
    things you can do to a conversation. What it is not is a project manager: creating a project,
    renaming one, dragging a conversation into it, and the import sections all live in this
    component and nowhere else. Rebuilding that in the surface would be a second implementation
    of the application's filing system, free to disagree with the first about where a
    conversation actually is.

    So it is handed over whole, the way the sixteen screens are, and Lambda offers both: the
    light list for finding something, and this for filing it.
  */
  const [sidebarSections, setSidebarSections] = useState(loadSidebarVisibility);
  useEffect(() => {
    const local = () => setSidebarSections(loadSidebarVisibility());
    const remote = (event: StorageEvent) => { if (event.key === SIDEBAR_VISIBILITY_KEY || event.key === null) local(); };
    window.addEventListener(SIDEBAR_VISIBILITY_EVENT, local);
    window.addEventListener('storage', remote);
    return () => { window.removeEventListener(SIDEBAR_VISIBILITY_EVENT, local); window.removeEventListener('storage', remote); };
  }, []);

  /*
    Which sections the tree shows, read from the same place the rail reads it and kept in step
    with the box in Settings. Read once on mount and never again, and ticking "Projects" would
    take effect on the next reload -- the setting is a chokepoint only if something listens.
  */
  const conversationTree = (
    <div className="flex h-full min-h-0 flex-col">
      <input
        value={threadSearch}
        placeholder="Search conversations"
        onChange={(event) => setThreadSearch(event.target.value)}
        className="m-2 shrink-0 rounded border border-line bg-surface-2 px-2 py-1 text-xs text-ink outline-none focus:border-primary"
      />
      <div className="min-h-0 flex-1 overflow-auto">
        <Sidebar
          visibility={sidebarSections}
          threads={threads}
          projects={sidebarWorkspace.state.projects}
          pinned={pinned}
          activeProjectId={activeProjectId}
          activeThreadId={activeThreadId}
          search={threadSearch}
          workspace={sidebarWorkspace}
          drafts={drafts}
          working={workingThreads}
          onSelectThread={handleSelectThread}
          onSelectProject={handleSelectProject}
          onOpenPinned={handleOpenPinned}
          onUnpin={handleUnpin}
          onDeleteThread={(id) => setPendingDelete(threads.find((thread) => thread.id === id) ?? null)}
          onRenameThread={handleRenameThread}
          onPinThread={handlePinThread}
          onImportChats={(source) => { setImportSource(source); navigatePage('imports'); }}
        />
      </div>
    </div>
  );

  const composerElement = (incoming?: React.ReactNode) => (
  <ChatComposer
    incoming={incoming}
    variant={promptDock ? 'band' : 'float'}
    onVoice={openVoice}
    voiceActive={dictationActive}
    suggestion={followUpSuggestion(activeThread?.messages ?? [], activeThreadIsStreaming)}
    // Keyed by conversation: a switch remounts it, so the draft it restores and
    // the draft it reports can never belong to two different threads at once.
    key={activeThreadId}
    ref={composerRef}
    threadId={activeThreadId}
    draft={drafts[activeThreadId]}
    handoff={composerHandoff}
    onDraftChange={handleDraftChange}
    onLateAttachments={handleLateAttachments}
    onSubmit={(text, attachments) => {
      const accepted = handleSubmit(text, attachments);
      if (accepted) chatOutputs.emit('sent', activeThreadId, text);
      return accepted;
    }}
    // Loading blocks new requests while Stop and model selection stay available.
    disabled={
      !hydrated ||
      !!restartPreparing ||
      activeThreadIsStreaming ||
      !!modelUnavailableReason ||
      !!hagHistoryBlockedReason ||
      sourceLoading ||
      sourceUnreachable
    }
    disabledReason={
      !restartPreparing && !activeThreadIsStreaming
        ? (modelUnavailableReason ?? hagHistoryBlockedReason ?? sourceBlockedReason)
        : undefined
    }
    sourceHint={!activeThreadIsStreaming && !modelUnavailableReason && readiness.state === 'startable' ? readiness.detail : undefined}
    sourceNotice={<HagPreviewNotice sourceId={resolvedProvider?.id} onManage={() => openSettings({ section: 'experimental' })} />}
    textOnly={resolvedProvider?.id === HAG_SOURCE_ID}
    onHeightChange={resolvedProvider?.id === HAG_SOURCE_ID ? setHagComposerHeight : undefined}
    streaming={activeThreadIsStreaming}
    onStop={handleStopTurn}
    placeholder={resolvedProvider?.id === HAG_SOURCE_ID ? 'Ask Qwen3-0.6B a short question' : `Write a message for ${assistant.name}`}
    providers={providers}
    providerId={resolvedProvider?.id ?? ''}
    modelId={selectedModel?.id ?? ''}
    thinking={thinking && thinking.levels.length > 1
      ? { levels: thinking.levels, description: thinking.description, value: thinkingLevel, onChange: changeThinkingLevel }
      : undefined}
    onOpenModels={() => {
      setModelSelection(null);
      showModelLibrary();
    }}
    access={access}
    onChangeAccess={updateAccess}
    accessError={currentWorkspaceState?.available === false ? currentWorkspaceState.reason :
      activeThreadIsStreaming ? accessErrors[activeThreadId ?? ''] : undefined}
    workspace={workspace}
    workspaceConfirmed={workspaceConfirmed}
    onChooseWorkspace={async () => {
      try { return await chooseChatWorkspace(); }
      catch (error) {
        showToast({ tone: 'danger', title: 'Could not change chat folder',
          body: error instanceof Error ? error.message : String(error), key: 'chat-folder' });
        return null;
      }
    }}
    onConfirmWorkspace={() => {
      if (!workspace) return;
      const threadId = activeThreadId;
      const expectedPath = workspace;
      void checkpointForCoordination(threadId)
        .then(() => window.electronAPI.mcp.confirmWorkspace(threadId, expectedPath))
        .then(refreshWorkspace)
        .catch((error) => {
          console.error('Could not confirm conversation workspace:', error);
          changeTurns((current) => noteError(current, threadId, error instanceof Error ? error.message : String(error)));
        });
    }}
    onSteer={handleSteer}
    pendingSteer={!!visibleSteer && !visibleSteer.delivered}
  />
  );

  /*
    The application's own pages, declared once.

    They used to be a chain of ternaries inside the legacy shell's `<main>`, which made them
    things that only a shell with a route could show. Lambda has no routes -- it has a desktop
    and cards -- so in the new interface every one of these screens was simply unreachable:
    Settings, the model library, the whiteboard, the security review, all of it.

    Declaring them here is the same move the transcript and the composer already made. The host
    renders the page, the surface decides what showing it means, and neither has to know the
    other's job. The legacy shell reads this list and puts the page in its main area; Lambda
    reads it and puts the page in a card. One definition, so there is nothing to drift.

    `leave` and `open` come from whichever surface is asking: going back to the chat and closing
    a card are the same intention expressed in two interfaces.
  */
  const hostPages: HostPage[] = [
    {
      id: 'settings',
      title: 'Settings',
      says: 'Models, memory, tools, plugins and everything else the application keeps.',
      render: ({ leave, open }) => (
        <SettingsPage
          sources={providers}
          selectedBackendId={resolvedProvider?.id}
          onSelectBackend={(providerId, modelId) => handleSelectModel(providerId, modelId, undefined, true)}
          target={settingsTarget}
          onNavigate={(target) => { setModelSelection(null); modelSettingsReturn.current = null; setSettingsTarget(target); }}
          onSourcesChanged={refreshProviders}
          onClose={() => {
            setModelSelection(null);
            if (modelSettingsReturn.current) { setSettingsTarget(modelSettingsReturn.current); modelSettingsReturn.current = null; }
            else leave();
          }}
          onOpenMemory={() => openSettings({ section: 'memory' })}
          onOpenModels={() => showModelLibrary(undefined, true)}
          workspacePath={workspace}
          workspaceThreadId={activeThreadId}
          botChatEnabled={!!publicBotChat?.enabled}
          onUseSkill={(name) => composeNewDraft(`$${name} `)}
          content={{
            migration: <ProfileMigrationPanel projects={importProjects} projectId={newChatProjectId}
              threadCount={threads.length} onOpenThread={handleSelectThread} onSourcesChanged={refreshProviders}
              onOpenSources={() => setSettingsTarget({ section: 'models', detail: 'sources' })} />,
            memory: <div className="space-y-6"><PensieveLibraryPanel workspace={workspace} threadId={activeThreadId} />
              <MemoryPage embedded threadId={activeThreadId} onClose={leave} /></div>,
            models: <HubPage embedded providers={providers}
              providerId={modelSelection ? modelSelection.providerId ?? '' : resolvedProvider?.id ?? ''}
              modelId={modelSelection ? modelSelection.modelId ?? '' : selectedModel?.id ?? ''}
              selection={modelSelection ?? undefined} onClose={leave}
              onOpenSettings={(target) => openSettings(target ?? { section: 'models', detail: 'sources' })}
              onOpenSetup={() => setShowSetup(true)}
              onUseModel={(providerId, modelId, workloadId, alreadySelected) => {
                if (modelSelection) modelSelection.onSelect(providerId, modelId);
                else handleSelectModel(providerId, modelId, workloadId, alreadySelected);
                setModelSelection(null);
                if (modelSettingsReturn.current) setSettingsTarget(modelSettingsReturn.current);
                else leave();
                modelSettingsReturn.current = null;
              }} />,
          }}
          onOpenSetup={() => setShowSetup(true)}
          onOpenBotChat={() => open('bot-chat')}
        />
      ),
    },
    {
      id: 'bot-chat',
      title: 'Bot chat',
      says: 'Public channels across projects on this computer.',
      render: ({ leave, open }) => (
        <BotChatPage draftState={publicBotChatDrafts} onClose={leave} onOpenSettings={() => open('settings')}
          onOpenThread={(id) => { if (!threads.some((thread) => thread.id === id)) return false; handleSelectThread(id); return true; }} />
      ),
    },
    {
      id: 'comms',
      title: 'Comms',
      says: 'Messages from the services this conversation is connected to.',
      render: ({ leave }) => (
        <ConnectionsPage key="comms" api={window.electronAPI.connections} plugin="comms" threadId={activeThreadId} workspace={workspace} onClose={leave} />
      ),
    },
    {
      id: 'email',
      title: 'Email',
      says: 'Mail from the accounts this conversation is connected to.',
      render: ({ leave }) => (
        <ConnectionsPage key="email" api={window.electronAPI.connections} plugin="email" threadId={activeThreadId} workspace={workspace} onClose={leave} />
      ),
    },
    {
      id: 'security',
      title: 'Security',
      says: 'What the workspace scan found, and where it found it.',
      render: ({ leave, open }) => (
        <SecurityPage api={window.electronAPI.security} threadId={activeThreadId}
          workspace={activeThread?.workspaceBinding?.confirmed ? activeThread.workspaceBinding.path : null} localSecretsOnly
          onClose={leave} onOpenFile={(path, line) => {
            void environmentActions.open(workspace, activeThreadId, activeThread?.title).then((opened) => {
              if (opened) { open('environment'); void environmentActions.reveal(path, line); }
            });
          }} />
      ),
    },
    {
      id: 'features',
      title: 'Features',
      says: 'What is switched on in this install, and what it costs.',
      render: ({ leave }) => <FeaturesPage api={window.electronAPI.features} onClose={leave} />,
    },
    {
      id: 'cluster',
      title: 'Cluster',
      says: 'The machines this install can reach, and what they are running.',
      render: ({ leave }) => (
        <ClusterPage api={window.electronAPI.cluster} onClose={leave} onOpenPairing={() => openSettings({ section: 'models', detail: 'nodes' })} />
      ),
    },
    {
      id: 'developer',
      title: 'Developer',
      says: "Antimatter's own diagnostics, logs and switches.",
      render: ({ leave }) => <DeveloperPage onClose={leave} />,
    },
    {
      id: 'imports',
      title: 'Import chats',
      says: 'Bring conversations in from another tool.',
      render: ({ leave }) => (
        <ImportChatsPage key={importSource} source={importSource} projects={importProjects} projectId={newChatProjectId}
          threadCount={threads.length} onClose={leave} onOpenThread={handleSelectThread}
          onChooseAntimatter={() => setImportSource('antimatter')} />
      ),
    },
    {
      id: 'scheduled',
      title: 'Scheduled',
      says: 'Turns set to run on their own, and what they did.',
      render: ({ leave }) => (
        <div className="flex min-h-0 flex-1 flex-col">
          <header className="flex items-center justify-between border-b border-line bg-surface-2 px-4 py-3">
            <h1 className="text-sm font-semibold">Scheduled</h1>
            <button type="button" onClick={leave} className="text-xs text-ink-2 hover:text-ink">Done</button>
          </header>
          <TasksPanel scheduledOnly />
        </div>
      ),
    },
    {
      id: 'pull-requests',
      title: 'Pull requests',
      says: 'Open pull requests for this workspace, and a review to start from.',
      render: ({ leave }) => (
        <PullRequestsPage key={activeThread?.workspaceBinding?.identity}
          workspace={workspaceConfirmed ? workspace : null} threadId={activeThreadId}
          onOpenTerminal={() => {
            revealTerminal();
            void startTerminal(workspace).catch((error) => console.error('Could not open terminal:', error));
          }}
          onClose={leave} onReview={(prompt) => composeNewDraft(prompt, true)} />
      ),
    },
    {
      id: 'prompt-studio',
      title: 'Prompt studio',
      says: 'Draft, check and run a prompt for this conversation.',
      render: ({ leave }) => (
        <PromptStudioPage
          threadId={activeThreadId}
          threadTitle={activeThread?.title || 'New chat'}
          draft={drafts[activeThreadId ?? '']}
          onDraftChange={handleDraftChange}
          onRun={(text, attachments) => handleSubmit(text, attachments)}
          onNewChat={(text, attachments, options) => composeNewDraft(text, false, attachments, options)}
          onOpenChat={leave}
          providerId={resolvedProvider?.id}
          modelId={selectedModel?.id}
          projects={promptStudioProjects}
          defaultProjectId={promptStudioInbox}
          runBlockedReason={
            !hydrated ? 'Loading conversations…' : activeThreadIsStreaming ? `${assistant.name} is still answering in this chat.`
              : restartPreparing ? 'Antimatter is restarting.'
                : modelUnavailableReason ?? hagHistoryBlockedReason ?? sourceBlockedReason ?? undefined
          }
          tokenBudget={selectedModel?.contextWindow}
          modelName={selectedModel?.name || selectedModel?.id}
        />
      ),
    },
    {
      id: 'universe',
      title: 'Universe',
      says: `Use the workbench with ${assistant.name} alongside it.`,
      /*
       * Atoma is passed as a callback rather than mounted inside the page: the conversation is
       * application state and where the panel sits is part of a universe's layout, so each side
       * owns the half it actually knows about. The thread, the model and the submit path are the
       * same ones the chat uses — there is no second conversation and no second turn loop.
       */
      render: ({ leave, open }) => (
        <UniversePage
          onLeave={leave}
          assistantName={assistant.name}
          // Code is a universe served by a page it already had. The switcher goes there rather
          // than assembling a worse copy of the Code tab out of generic panels.
          onOpenPage={(target) => open(target)}
          onManageConnections={() => openSettings({ section: 'models', detail: 'sources' })}
          atoma={(control) => (
            <AtomaDock
              messages={activeThread?.messages ?? []}
              threadTitle={activeThread?.title || 'New chat'}
              assistantName={assistant.name}
              streaming={activeThreadIsStreaming}
              blockedReason={
                restartPreparing
                  ? 'Antimatter is restarting.'
                  : modelUnavailableReason ?? hagHistoryBlockedReason ?? sourceBlockedReason ?? undefined
              }
              onSubmit={(text) => void handleSubmit(text, [])}
              placement={control.placement}
              onPlacement={control.onPlacement}
              onClose={control.onClose}
              context={control.context}
            />
          )}
        />
      ),
    },
    {
      id: 'whiteboard',
      title: 'Whiteboard',
      says: 'The scene for this conversation, drawn with the model.',
      render: ({ leave }) => (
        <WhiteboardPage
          threadId={activeThreadId}
          threadTitle={activeThread?.title || 'New chat'}
          onLeave={leave}
        />
      ),
    },
    {
      id: 'achievements',
      title: 'Achievements',
      says: 'What this install has been used for, kept as a record.',
      render: ({ leave }) => <AchievementsPage onLeave={leave} />,
    },
    {
      id: 'environment',
      title: 'Environment',
      says: 'The workspace: projects, code, language tools and debugging.',
      render: ({ leave }) => (
        <>
          <EnvironmentPage key={activeThreadId} onLeave={leave}
            workspaceContext={{ threadId: activeThreadId, title: activeThread?.title || 'New chat',
              path: currentWorkspaceState?.path || workspace, identity: currentWorkspaceState?.identity, available: currentWorkspaceState?.available !== false,
              reason: currentWorkspaceState?.reason, ready: hydrated && !!currentWorkspaceState &&
                (currentWorkspaceState.available === false || (currentWorkspaceState.path === workspace &&
                  currentWorkspaceState.identity === activeThread?.workspaceBinding?.identity)) }}
            onChooseWorkspace={chooseChatWorkspace} onBindWorkspace={bindChatWorkspace} />
          {/*
            The core floats over the editor, and only there -- it is a coding companion, not a
            mascot. It used to be mounted beside the shell and gated on the page being the
            editor, which under Lambda is never true: the editor is a card and the page is still
            the chat. Mounted with the page instead, it travels with it, into a card or out of
            one, and the gate is the page's own presence rather than a route.
          */}
          <Avatar
            assistantName={assistant.name}
            source={{
              providerId: resolvedProvider?.id ?? '',
              model: selectedModel?.id ?? '',
              accessMode: access.mode,
            }}
          />
        </>
      ),
    },
  ];

  /** Showing one of them the way the legacy shell does: in the main area, with a route. */
  const openPage = hostPages.find((entry) => entry.id === page);
  const pageControls: PageControls = {
    leave: () => setPage(page === 'settings' ? settingsReturnPage : 'chat'),
    open: (id) => navigatePage(id as AppPage),
  };

  /*
    What the application is showing over everything, whatever the interface.

    First-run setup, a chat being recovered, "delete this conversation?", the overlay while a
    source loads, the dimming while a new version restarts. None of these is a page and none of
    them is chrome: they are the application asking a question or reporting a state, and the
    answer has to be reachable in whichever shell is drawing.

    They used to live in the legacy shell's tree alone, so under Lambda none of them rendered.
    That is worse than missing: a confirmation nobody can see is a delete that silently never
    happens, and first-run setup that cannot open is an install that cannot be finished.

    Declared once here and rendered by both, for the same reason as the pages and the composer.
  */
  const hostOverlays = (
    <>
      {recovery && <RecoverChatDialog
        sourceTitle={recovery.thread.title}
        messages={recovery.thread.messages}
        running={!!recovery.runId && runOf(turns, recovery.thread.id) === recovery.runId}
        onCreate={createRecoveryChat}
        onClose={() => setRecovery(null)}
      />}
      {pendingDelete && (
        <ConfirmDialog
          title="Delete this conversation?"
          message={`"${pendingDelete.title}" and its ${pendingDelete.messages.length} ${
            pendingDelete.messages.length === 1 ? 'message' : 'messages'
          } will be gone. This cannot be undone.`}
          confirmLabel="Delete"
          tone="danger"
          onConfirm={handleConfirmDelete}
          onCancel={() => setPendingDelete(null)}
        />
      )}
      {!showSetup && page === 'chat' && sourceLoading && loadingSince !== null && (
        <SourceLoadingOverlay
          sourceName={resolvedProvider?.name ?? 'The selected source'}
          modelId={selectedModel?.id ?? activeModelId ?? 'the model'}
          detail={readiness.detail}
          since={loadingSince}
          onStop={activeThreadIsStreaming ? handleStopTurn : undefined}
          onChooseModel={() => { setModelSelection(null); showModelLibrary(); }}
        />
      )}
      {showSetup && <SetupWizard onClose={() => setShowSetup(false)} onOpenModels={() => { setShowSetup(false); showModelLibrary(); }} onOpenRemoteSettings={() => { setShowSetup(false); openSettings({ section: 'devices' }); }}
        onOpenMigration={() => { setShowSetup(false); openSettings({ section: 'migration' }); }} />}
      {showHagWelcome && <HagWelcomeDialog controller={hagExperimental} onEnabled={refreshProviders} />}
      {restartPreparing && (
        <div
          className="pointer-events-none absolute inset-0 z-[100] cursor-wait bg-surface/5"
          aria-label={`Preparing Antimatter ${restartPreparing.version} restart`}
        />
      )}
    </>
  );

  /*
    What the host hands Lambda. Built here, beside the legacy render, so the two interfaces
    cannot drift: there is one composer and one transcript, and both shells show that one.
  */
  const chatSurface: ChatSurface = {
    listen: chatOutputs.listen,
    insertDraft(thread, text) {
      const composer = composerRef.current;
      if (!composer || !hydratedRef.current || restartPreparingRef.current ||
          conversationSnapshotRef.current.activeThreadId !== thread || !text.trim()) return false;
      const draft = composer.currentDraft();
      const next = [draft.text, text].filter(Boolean).join('\n\n');
      composer.setText(next);
      handleDraftChange(thread, { ...draft, text: next });
      return true;
    },
    /*
      The conversation area, not only the messages.

      Everything that happens *over* a conversation is in here: the empty state, the panel of
      runs beside the transcript, the sheet for one subagent, the connected-chats panel, and the
      record of failures this conversation has collected. Each of those was written as a sibling
      of the transcript in the legacy chat area, which is a layout fact, not a meaning -- so
      handing over the messages alone left four things that exist, are reachable by keyboard or
      by a button elsewhere, and had nowhere at all to appear.

      An empty conversation belongs here for the same reason: it is a state the application has
      something to say about, and a surface handed only the messages would show a blank card to
      exactly the person who needs that most.

      The wrapper is measured and positioned. Measured, because how much room the conversation
      has is what decides whether the runs panel fits beside it -- under Lambda that is the
      card's width, and the observer was on a div the legacy shell alone rendered, so the width
      was zero and the panel never fitted. Positioned, because the overlay places itself against
      its nearest positioned ancestor, which should be this area and not whatever the shell
      happens to have.
    */
    transcript: (
      <>
        {activeThreadIsStreaming && currentInference?.phase === 'prefill' && (
          <div className="shrink-0 px-3 pb-1" aria-live="polite">
            <InferencePromptStatus active metrics={currentInference} />
          </div>
        )}
        <div
          ref={setConversationArea}
          /*
            Room to scroll clear of a prompt that floats over the conversation. That is a legacy
            arrangement: under Lambda the composer is a card of its own and overlaps nothing, so
            the padding would be a gap with nothing in it.
          */
          className={`relative min-h-0 flex-1 overflow-hidden ${lambdaSurface || promptDock ? '' : 'pb-28'}`}
          style={!lambdaSurface && !promptDock && resolvedProvider?.id === HAG_SOURCE_ID
            ? { paddingBottom: hagComposerHeight + 16 }
            : undefined}
        >
          {emptyState ? (
            <EmptyState
              seed={activeThread?.createdAt ?? 0}
              hasSources={providers.length > 0}
              workspace={access.directory}
              name={person?.name || null}
            />
          ) : renderConversation(activeThreadId)}

          {activeThread && !coordinationOpen && !emptyState && (
            <ConversationOverlay panelShown={panelShown} panelWidth={panelWidth} sheetWidth={sheetWidth}
              messages={activeThread.messages} isActive={activeThreadIsStreaming}
              taskId={openSubagentId} subagent={openSubagent} onOpenSubagent={showSubagent}
              onOpenOutput={async ({ path, receipt }) => {
                if (!receipt) throw new Error('This output has no verified record for the current conversation.');
                const threadId = activeThread.id;
                await checkpointForCoordination(threadId);
                if (conversationSnapshotRef.current.activeThreadId !== threadId) throw new Error('The active conversation changed.');
                const output = await window.electronAPI.outputs.open(threadId, path, receipt);
                if (output.kind !== 'editor') return;
                const current = conversationSnapshotRef.current;
                const selected = current.threads.find((thread) => thread.id === threadId);
                if (current.activeThreadId !== threadId || selected?.workspaceBinding?.identity !== output.identity) {
                  throw new Error('The conversation or its workspace changed.');
                }
                await environmentActions.revealReportedOutput(output, threadId, selected.title);
                if (conversationSnapshotRef.current.activeThreadId === threadId) openSurfacePage('environment');
              }}
              onCloseSubagent={() => setOpenSubagentId(null)} onAttach={() => composerRef.current?.openFiles()} />
          )}
          {activeThread && <ChatCoordinationPanel
            api={window.electronAPI.chatCoordination}
            threadId={activeThread.id} threadTitle={activeThread.title} workspaceKey={activeThread.directory ?? ''}
            open={coordinationOpen} running={activeThreadIsStreaming}
            canContinue={hydrated && !!resolvedProvider && !!selectedModel && !sourceLoading && !sourceUnreachable && !restartPreparing}
            beforeLoad={checkpointForCoordination} onPendingChange={updateCoordinationPending}
            onOpenThread={(id) => { if (threads.some((thread) => thread.id === id)) handleSelectThread(id); }}
            onContinue={() => handleSubmit('Continue with the notes from connected chats.', [])}
            onClose={() => setCoordinationOpen(false)}
          />}
          {/*
            In the conversation area rather than beside the shell, where it was gated on the
            route being the chat. Under Lambda the route is always the chat and the conversation
            may not be on screen at all, so the honest gate is this area's own presence.
          */}
          {debugOverlay && <InferenceDebugOverlay
            events={activeInferenceEvents}
            active={activeThreadIsStreaming}
            sourceName={activeTurn.source?.name}
            onClose={toggleDebugOverlay}
          />}
        </div>
        <ChatDiagnostics messages={activeThread?.messages ?? []} />
      </>
    ),
    /* What the application is saying about this turn: speed, context, and anything that failed. */
    status: (
      <ChatHeader
        assistantName={assistant.name}
        /*
          The toggle for connected chats, which is only honest now that the panel it opens
          renders in both shells. A button that opens nothing is worse than an absent one, so
          while the panel was legacy-only this was deliberately left off.
        */
        coordination={activeThread && window.electronAPI.chatCoordination ? {
          open: coordinationOpen,
          pending: coordinationPending.threadId === activeThread.id ? coordinationPending.count : 0,
          onToggle: () => setCoordinationOpen((current) => !current),
        } : undefined}
        debug={{ open: debugOverlay, onToggle: toggleDebugOverlay }}
        stats={activeTurn.stats}
        inference={currentInference}
        sessionStartedAt={sessionStartedAt}
        error={activeTurn.error}
        context={activeTurn.context}
        thread={activeThread ? { id: activeThread.id, title: activeThread.title } : null}
        onRecover={hydrated && activeThread?.messages.length ? openRecovery : undefined}
        notesReady={hydrated}
        prepareNotes={async (threadId) => {
          if (activeThread?.id === threadId && (activeThread.revision ?? 0) > 0) return true;
          try {
            await checkpointForCoordination(threadId);
            return true;
          } catch (error) {
            showToast({ tone: 'danger', title: 'Could not open chat notes',
              body: error instanceof Error ? error.message : String(error), key: 'chat-notes' });
            return false;
          }
        }}
        source={activeTurn.runId ? activeTurn.source : resolvedProvider ?? null}
        viewMode={viewMode}
        onChangeViewMode={handleChangeViewMode}
      />
    ),
    error: activeTurn.error,
    tree: conversationTree,
    /* The prompt area: the composer, and the two things that live with it. */
    composer: (incoming) => (
      <>
        {steerElement}
        {voiceElement}
        {composerElement(incoming)}
      </>
    ),
    conversations: threads.map((thread) => ({
      id: thread.id,
      title: thread.title || 'New conversation',
      updatedAt: thread.pinnedAt ?? thread.createdAt,
      pinned: thread.pinnedAt !== undefined,
      messages: thread.messages.length,
      group: projectNames.get(thread.projectId),
    })),
    active: activeThreadId,
    ready: hydrated,
    select: handleSelectThread,
    create: handleNewThread,
    rename: handleRenameThread,
    // The host's own delete, confirmation and all -- the dialog is in `hostOverlays`, so it
    // appears in whichever shell is drawing.
    remove: (id) => setPendingDelete(threads.find((thread) => thread.id === id) ?? null),
    pin: handlePinThread,
    streaming: activeThreadIsStreaming,
    title: activeThread?.title || 'New conversation',
    activityPanel: panelAvailable ? {
      open: panelShown && !coordinationOpen,
      toggle: () => {
        if (coordinationOpen) {
          setCoordinationOpen(false);
          if (panelShown) return;
        }
        if (compactPanel) {
          setCompactPanelOpen((open) => !open);
          setOpenSubagentId(null);
        } else handleTogglePanel();
      },
    } : undefined,
    view: {
      mode: viewMode,
      modes: CHAT_VIEW_MODES.map(({ id, label, description }) => ({ id, label, description })),
      set: (mode) => handleChangeViewMode(mode as ViewMode),
    },
    pages: hostPages,
    navigation: surfaceNavigation,
    openPage: (id) => navigatePage(id as AppPage),
  };

  if (surface === 'lambda') {
    return (
      <ShellProvider value={shell}>
        <PluginHostProvider context={pluginContext}>
        <DetachedShellBridge />
        <ConversationUiProvider value={conversationUi}>
        <PreviewPanelProvider value={previewPanel}>
        <ChatSurfaceProvider value={chatSurface}>
          {/*
            The host's own chrome is gone -- no window frame, no rails, no panels. Lambda draws
            the surface and everything on it. What stays is every provider, because the state
            behind them is the application and the interface was only ever a view of it.
          */}
          <div data-antimatter-surface="lambda" ref={appRootRef} className="relative h-screen w-screen overflow-hidden bg-surface text-ink">
            <LambdaShell />
            {hostOverlays}
            <ToastHost />
          </div>
        </ChatSurfaceProvider>
        </PreviewPanelProvider>
        </ConversationUiProvider>
        </PluginHostProvider>
      </ShellProvider>
    );
  }

  return (
    <ShellProvider value={shell}>
      <PluginHostProvider context={pluginContext}>
      <DetachedShellBridge />
      <ConversationUiProvider value={conversationUi}>
      <PreviewPanelProvider value={previewPanel}>
      <div
        data-antimatter-surface="legacy"
        ref={appRootRef}
        className="relative flex h-screen w-screen flex-col overflow-hidden bg-surface text-ink"
        aria-busy={restartPreparing ? true : undefined}
      >
        <WindowChrome />
        <div className="relative z-[45] flex shrink-0 flex-wrap items-center gap-x-3 border-b border-line bg-surface-2 px-2 py-0.5 empty:hidden">
          <PluginMenuBar />
          <PluginToolbar location="workspace" />
        </div>
        <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {!sidebarOpen && <aside className="shrink-0 border-r border-line bg-surface-2 p-1">
          <button type="button" className="rounded p-1.5 text-ink-2 hover:bg-surface-3" aria-label="Show sidebar" title="Show sidebar" onClick={() => setSidebarOpen(true)}><PanelLeftOpen size={16} /></button>
        </aside>}
        <div className={sidebarOpen ? 'flex shrink-0' : 'hidden'}>
        <LeftRail
          onCollapse={() => setSidebarOpen(false)}
          threads={threads}
          workspace={sidebarWorkspace}
          projects={sidebarWorkspace.state.projects}
          pinned={pinned}
          activeProjectId={activeProjectId}
          activeThreadId={activeThreadId}
          search={threadSearch}
          page={page}
          botChatEnabled={!!publicBotChat?.enabled}
          onSearchChange={setThreadSearch}
          onSelectThread={handleSelectThread}
          onSelectProject={handleSelectProject}
          onOpenPinned={handleOpenPinned}
          onUnpin={handleUnpin}
          onDeleteThread={(id) => setPendingDelete(threads.find((thread) => thread.id === id) ?? null)}
          onRenameThread={handleRenameThread}
          onPinThread={handlePinThread}
          onNewThread={handleNewThread}
          onChangePage={navigatePage}
          onOpenToolWindow={toolWindows.toggle}
          isToolWindowOpen={toolWindows.isOpen}
          drafts={drafts}
          working={workingThreads}
          onOpenUpdates={() => openSettings({ section: 'application' })}
          onImportChats={(source) => { setImportSource(source); setPage('imports'); }}
        />
        </div>

        {/* Tool windows dock around the main area: left and right beside it, bottom beneath both. */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <div className="flex min-h-0 min-w-0 flex-1">
            <Dock anchor="left" layout={toolWindows} />

            <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden bg-surface">
              {/* Drops over the conversation rather than shortening it. Ctrl+` toggles it. */}
              <DropConsole layout={toolWindows} />

              <PageErrorBoundary onLeave={() => setPage('chat')}>
              {openPage ? openPage.render(pageControls) : (
                <>
                  <ChatHeader
                    assistantName={assistant.name}
                    coordination={activeThread && window.electronAPI.chatCoordination ? {
                      open: coordinationOpen,
                      pending: coordinationPending.threadId === activeThread.id ? coordinationPending.count : 0,
                      onToggle: () => setCoordinationOpen((current) => !current),
                    } : undefined}
                    debug={{ open: debugOverlay, onToggle: toggleDebugOverlay }}
                    stats={activeTurn.stats}
                    inference={currentInference}
                    sessionStartedAt={sessionStartedAt}
                    error={activeTurn.error}
                    context={activeTurn.context}
                    thread={activeThread ? { id: activeThread.id, title: activeThread.title } : null}
                    onRecover={hydrated && activeThread?.messages.length ? openRecovery : undefined}
                    notesReady={hydrated}
                    prepareNotes={async (threadId) => {
                      if (activeThread?.id === threadId && (activeThread.revision ?? 0) > 0) return true;
                      try {
                        await checkpointForCoordination(threadId);
                        return true;
                      } catch (error) {
                        showToast({ tone: 'danger', title: 'Could not open chat notes',
                          body: error instanceof Error ? error.message : String(error), key: 'chat-notes' });
                        return false;
                      }
                    }}
                    source={activeTurn.runId ? activeTurn.source : resolvedProvider ?? null}
                    viewMode={viewMode}
                    onChangeViewMode={handleChangeViewMode}
                    panel={
                      viewMode === 'transcript' && !emptyState
                        ? { open: panelOpen, available: panelFits, onToggle: handleTogglePanel }
                        : undefined
                    }
                  />

                  <div className="shrink-0 border-b border-line bg-surface-2 px-3 py-0.5 empty:hidden">
                    <PluginToolbar location="chat" />
                  </div>
                  {/* The same node Lambda is handed: one conversation area, two shells. */}
                  {chatSurface.transcript}

                  {steerElement}
                  {voiceElement}
                  <PromptSurface docked={promptDock} layout={toolWindows}>
                  {composerElement()}
                  </PromptSurface>
                </>
              )}
              </PageErrorBoundary>
            </main>

            <Dock anchor="right" layout={toolWindows} />
          </div>

          <Dock anchor="bottom" layout={toolWindows} />
        </div>

        <ToolStripe layout={toolWindows} />
        <FloatingLayer layout={toolWindows} />

        {hostOverlays}
        {/*
          Last in the shell and position: fixed, so a notice is not clipped by whichever panel
          raised it. Renders nothing at all while the list is empty.
        */}
        <ToastHost />
        </div>
      </div>
      </PreviewPanelProvider>
      </ConversationUiProvider>
      </PluginHostProvider>
    </ShellProvider>
  );
}
