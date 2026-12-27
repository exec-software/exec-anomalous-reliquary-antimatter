import { codeGraph } from './codeGraph';
import { modelStudio } from './modelStudio';
import { nibEngine } from './nibEngine';
import { lambdaRelay } from './lambdaRelay';
import { lambdaBackground } from './lambdaBackground';
import { matrix } from './matrix';
import { doom } from './doom';
import { achievementsBridge } from './achievements';
import { scheduleWorkspaceReadArchive } from './workspaceReadArchive';
import { checkpointConversations } from './conversationSnapshots';
import { answerLocalQuestion, approveLocalTool, cancelLocalChat, cancelLocalSteering, completeLocalChat, loadChatConversations, readHistoricalToolText, registerDesktopPage, saveChatConversations, setLocalChatAccess, steerLocalChat, streamAvatarChat, streamLocalChat } from './chat';
import { chatNotesBridge } from './chatNotes';
import { desktopUpdates, subscribeDesktopUpdates } from './desktopUpdates';
import { invoke, send, subscribe, subscribeBotChatChanges, subscribeProviderChanges } from './transport';
import { catalogLocalSkills, importLocalPlugin, readLocalSkill, setLocalPluginEnabled } from './localSkills';
import { bindWorkspace, chooseWorkspace, chooseWorkspaceFile, confirmWorkspace, currentEditorWorkspace, editorFiles } from './workspace';
import { buildNilProject, cancelNilProject, checkNilProject, createNilProject, describeNilProject, nilRunState, resizeNilTerminal, runCodeCommand, runNilProject, stopNilRun, suggestCodeCommand, writeNilTerminal } from './projectTools';
import { buildNativeProject, cancelNativeProject, inspectNativeProject, runNativeProject } from './nativeProjectTools';
import {
  codeFileDebuggable, debugJavaScript, currentDebugState, debugBreakpoints, debugNativeProject, debugNilProject, evaluateNilDebug, pauseNilDebug, resumeNilDebug,
  selectNilFrame, stepIntoNilDebug, stepOutNilDebug, stepOverNilDebug, stopNilDebug,
} from './debugTools';
import { queryNativeLanguage, queryNilLanguage, restartNativeLanguage } from './languageTools';
import { inspectNilModule } from './nilInspector';
import { terminalBridge } from './terminal';
import { codeReviewBridge } from './codeReview';
import { notificationsBridge } from './notifications';
import { actOnDesktopWindow, desktopWindowAuthority, waitForDesktopWindowAuthority, observeDesktopWindow, readDesktopWindow, updateDesktopPreferences, importV55DesktopSettings } from './desktopWindow';
import { pullRequestsBridge } from './pullRequests';
import { chatImportsBridge } from './chatImports';
import { closeAboutWindow, openAboutSupport, openAboutWindow } from './aboutWindow';
import { detachedWindows, waitForChildAuthority } from './detachedWindows';
import { observePreviewPage, previewPage } from './previewPage';
import { previewImage } from './previewImage';
import { chatAttachments } from './chatAttachments';
import { chooseAblationReport, imageWorkbench, installedUniverses, installUniverseLicence, removeUniverseLicence, saveWorkbenchLayout } from './imageWorkbench';
import { imageGeneration } from './imageGeneration';
import { inferencePlayground } from './inferencePlayground';
import { audioGeneration } from './audioGeneration';
import { adoptMovieOneOff, movieWorkbench } from './movieWorkbench';
import { movieQueue } from './movieQueue';
import { audioWorkbench } from './audioWorkbench';
import type { AgentDefinition, AgentTask, ConversationOutputOpen, GuardrailLimit, HubRootState, ImpulseSettings, ThinkingRetryKey, ToolGrantsState } from '../../renderer/src/types';
import { observeSnitchRecords, snitchRecords } from './snitchRecords';
import { REMOTE_IPC } from '../api/remoteIpc';
import { observeConversationChanges } from './remoteConversations';
import type { RemoteDesktopSteeringIdentity, RemoteDesktopTurnIdentity } from '../api/remoteDesktopTurns';
import { observeRemoteDesktopTurns, readRemoteDesktopTurns, steerRemoteDesktopTurn, stopRemoteDesktopTurn } from './remoteDesktopTurns';
import { inferenceCluster, inferenceNodes, listInferenceNodes, observeNodeAgentStatus } from './inferenceNodes';
import { NATIVE_PROJECT_IPC } from '../api/nativeProject';
import { localSecurity } from './security';
import { changeHubDownloads, subscribeHubDownloads } from './hubDownloads';
import packageMetadata from '../../package.json';
import { createAppearanceBridge } from './appearance';
import { normalizeDesktopPreferences } from '../api/desktopPreferences';
import type { SystemFontFamily } from '../api/fonts';
import type {
  ModelDeclaration,
  ModelMetadataPatch,
  ProviderConfig,
  PublicProviderConfig,
  ThinkingLevel,
  WireProtocol,
} from '../api/types';
import type { ProbeResult } from '../main/probe';
import type { SourceReadiness } from '../main/sourceReadiness';
import type { DeveloperSettings } from '../main/developerSettings';
import { promptLibraryMigration } from './promptLibraryImport';
import { sourceMigration } from './sourceImport';
import { profileMigration } from './profileMigration';
import { PROMPT_LIBRARY_IPC, type PromptEntryInput, type PromptLibrary, type PromptLibraryAPI } from '../api/promptLibrary';
import type { ReinterpretRequest, ReinterpretResult } from '../api/promptReinterpret';
import { vaultSettings } from './vaultSettings';
import type { MemoryPageState, MemoryPageTarget } from '../main/memory/page';
import type { Person } from '../main/memory/person';
import type { MemoryNote, MemoryScope, MemorySettings } from '../main/memory/store';
import type { SourceResidency } from '../main/residency';

const chromium = /(?:Chrome|Chromium)\/([\d.]+)/.exec(navigator.userAgent);
const webkit = /AppleWebKit\/([\d.]+)/.exec(navigator.userAgent);
const aboutInfo = {
  name: packageMetadata.desktopName,
  description: packageMetadata.description,
  version: packageMetadata.version,
  copyrightYear: new Date().getFullYear(),
  runtime: 'NIL',
  engine: chromium ? `Chromium ${chromium[1]}` : webkit ? `WebKit ${webkit[1]}` : 'Browser',
  platform: navigator.platform,
};

type HagState = import('../api/hag').HagExperimentalState;

async function performHagSetting(action: 'enable' | 'disable'): Promise<HagState> {
  const owner = await waitForDesktopWindowAuthority('Open HAG settings in the Antimatter desktop window.');
  await invoke<HagState>(`hag:${action}`, owner);
  const deadline = Date.now() + 16 * 60_000;
  while (Date.now() < deadline) {
    const operation = await invoke<{ pending: boolean; state: HagState }>('hag:operation', owner);
    if (!operation.pending) {
      if (operation.state.error) throw new Error(operation.state.error);
      return operation.state;
    }
    await new Promise<void>((resolve) => window.setTimeout(resolve, 500));
  }
  throw new Error('The HAG settings operation timed out.');
}

const hagControls: import('../api/hag').HagExperimentalAPI = {
  state: () => invoke<HagState>('hag:state'),
  enable: () => performHagSetting('enable'),
  disable: () => performHagSetting('disable'),
  dismissWelcome: async () => invoke('hag:dismissWelcome',
    await waitForDesktopWindowAuthority('Open HAG settings in the Antimatter desktop window.')),
  onChanged(callback) {
    let stopped = false;
    let timer: number | undefined;
    let previous = '';
    const publish = (next: HagState) => {
      const encoded = JSON.stringify(next);
      if (!stopped && encoded !== previous) {
        previous = encoded;
        callback(next);
      }
    };
    const refresh = async () => {
      try { publish(await hagControls.state()); }
      catch { /* The window can reconnect between observations. */ }
      finally { if (!stopped) timer = window.setTimeout(() => void refresh(), 1_200); }
    };
    const unsubscribe = subscribe('hag:changed', publish);
    return () => { stopped = true; window.clearTimeout(timer); unsubscribe(); };
  },
};

async function connectionsRequest<T>(operation: string, ...args: unknown[]): Promise<T> {
  const token = await waitForDesktopWindowAuthority('Open Comms or Email in the Antimatter desktop window.');
  return invoke<T>(`connections:${operation}`, token, ...args);
}

const connectionsAPI: import('../api/connections').ConnectionsAPI = {
  get: () => connectionsRequest('get'),
  enable: (plugin, enabled) => connectionsRequest('enable', plugin, enabled),
  registration: (input) => connectionsRequest('registration', input),
  connect: (input) => connectionsRequest('connect', input),
  disconnect: (id) => connectionsRequest('disconnect', id),
  async authorize(input) {
    const owner = await waitForDesktopWindowAuthority('Open Comms or Email in the Antimatter desktop window.');
    const attempt = await invoke<{ id: string; manual: boolean; url: string }>('connections:authorize', owner, input);
    try {
      await invoke('desktop:open-external', attempt.url, owner);
      return { id: attempt.id, manual: attempt.manual };
    } catch (error) {
      try { await invoke('connections:cancel-authorization', owner, attempt.id); }
      catch { /* Replacing the owning window also cancels the native attempt. */ }
      throw error;
    }
  },
  complete: (id, callback) => connectionsRequest('complete', id, callback),
  cancelAuthorization: (id) => connectionsRequest('cancel-authorization', id),
  access: (id, thread, read, send) => connectionsRequest('access', id, thread, read, send),
  projectAccess: (id, thread) => connectionsRequest('project-access', id, thread),
  folders: (id, cursor) => connectionsRequest('folders', id, cursor),
  messages: (id, folder, cursor) => connectionsRequest('messages', id, folder, cursor),
  message: (id, folder, message) => connectionsRequest('message', id, folder, message),
  send: (draft) => connectionsRequest('send', draft),
  receipt: (requestId) => connectionsRequest('receipt', requestId),
  onChanged(callback) {
    let active = true;
    let timer: number | undefined;
    let previous = '';
    const poll = async () => {
      try {
        const next = await connectionsAPI.get();
        const fingerprint = JSON.stringify(next);
        if (active && fingerprint !== previous) {
          previous = fingerprint;
          callback();
        }
      } catch { /* The active window can lose its authority. */ }
      finally { if (active) timer = window.setTimeout(poll, 1_500); }
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  },
};

async function nativeWorkspaceRequest<T>(channel: string, input?: { root: string }): Promise<T> {
  const workspace = currentEditorWorkspace();
  if (!workspace || (input && input.root !== workspace.root)) throw new Error('Open the Code workspace first.');
  const result = await invoke<T>(channel, input ?? workspace.root, workspace.threadId ?? '', workspace.identity);
  if (currentEditorWorkspace() !== workspace) throw new Error('The Code workspace changed.');
  return result;
}

function agentAuthority(): Promise<string> {
  if (window.location.pathname === '/detached.html') return waitForChildAuthority();
  return waitForDesktopWindowAuthority('Open Agents in the Antimatter desktop window.');
}

function goeticAuthority(): Promise<string> {
  if (window.location.pathname === '/detached.html') return waitForChildAuthority();
  return waitForDesktopWindowAuthority('Open the Goetic panel in Antimatter.');
}

function remoteAuthority(): Promise<string> {
  return waitForDesktopWindowAuthority('Open Remote settings in the Antimatter desktop window.');
}

window.electronAPI = {
  codeGraph,
  modelStudio,
  nibEngine,
  lambdaRelay,
  lambdaBackground,
  matrix,
  connections: connectionsAPI,
  security: localSecurity,
  features: {
    get: () => invoke('features:get'),
    update: (revision, mutation) => invoke('features:update', revision, mutation),
    configureApi: (enabled) => invoke('features:configure-api', enabled),
    onChanged: (callback) => {
      const unsubscribe = subscribe('features:changed', callback);
      let generation = 0;
      let pending = false;
      let active = true;
      const poll = async () => {
        if (pending || !active) return;
        pending = true;
        try {
          const current = await invoke<number>('features:sdk-revision');
          if (active && current !== generation) {
            generation = current;
            callback();
          }
        } catch { /* A profile switch may end this connection. */ }
        finally { pending = false; }
      };
      void poll();
      const timer = window.setInterval(poll, 750);
      return () => {
        active = false;
        window.clearInterval(timer);
        unsubscribe();
      };
    },
  } satisfies import('../api/features').FeaturesAPI,
  cluster: inferenceCluster,
  nativeProject: {
    inspect: inspectNativeProject,
    create: (input) => nativeWorkspaceRequest(NATIVE_PROJECT_IPC.create, input),
    createSource: (input) => nativeWorkspaceRequest(NATIVE_PROJECT_IPC.createSource, input),
    build: buildNativeProject,
    run: runNativeProject,
    debug: debugNativeProject,
    cancel: cancelNativeProject,
    onProgress: (callback) => subscribe(NATIVE_PROJECT_IPC.progress, callback),
    board: () => nativeWorkspaceRequest(NATIVE_PROJECT_IPC.board),
    saveBoard: (input) => nativeWorkspaceRequest(NATIVE_PROJECT_IPC.saveBoard, input),
    connectCards: (input) => nativeWorkspaceRequest(NATIVE_PROJECT_IPC.connectCards, input),
    language: {
      completion: (document) => queryNativeLanguage('completion', document),
      hover: (document) => queryNativeLanguage('hover', document),
      definition: (document) => queryNativeLanguage('definition', document),
      diagnostics: (document) => queryNativeLanguage('diagnostics', document),
      restart: restartNativeLanguage,
    },
  } satisfies import('../api/nativeProject').NativeProjectAPI,
  doom,
  pensieveLibrary: {
    get: async (workspace, threadId) => invoke('pensieve-library:get', workspace, threadId,
      await waitForDesktopWindowAuthority('Open the memory library in the Antimatter desktop window.')),
    update: async (input, threadId) => invoke('pensieve-library:update', input, threadId,
      await waitForDesktopWindowAuthority('Open the memory library in the Antimatter desktop window.')),
    onChanged: (callback) => subscribe('pensieve-library:changed', callback),
  } satisfies import('../api/pensieveLibrary').PensieveLibraryAPI,
  desktop: {
    initial: normalizeDesktopPreferences(null),
    get: () => invoke('desktop:get'),
    update: updateDesktopPreferences,
    importV55: importV55DesktopSettings,
    onChanged: (callback) => subscribe('desktop:changed', callback),
    windowState: readDesktopWindow,
    windowAction: actOnDesktopWindow,
    onWindowState: observeDesktopWindow,
  } satisfies import('../api/desktopPreferences').DesktopPreferencesAPI,
  chatNotes: chatNotesBridge,
  chatAttachments,
  sidebar: {
    load: () => invoke('sidebar:load'),
    update: (input) => invoke('sidebar:update', input),
  } satisfies import('../api/sidebar').SidebarApi,
  onSidebarChanged: (callback: () => void) => subscribe('sidebar:changed', callback),
  idleCompaction: {
    get: async () => invoke('idle-compaction:get', await waitForDesktopWindowAuthority()),
    update: async (patch) => invoke('idle-compaction:update', await waitForDesktopWindowAuthority(), patch),
    activity: async (threadId) => {
      const page = await registerDesktopPage();
      if (page) await invoke('idle-compaction:activity', await waitForDesktopWindowAuthority(), page, threadId);
    },
    onChanged: (callback) => {
      let previous = '';
      let active = true;
      let checking = false;
      const refresh = async () => {
        if (!active || checking) return;
        checking = true;
        try {
          const owner = await waitForDesktopWindowAuthority();
          if (!active) return;
          const state = await invoke<import('../api/idleCompaction').IdleCompactionState>('idle-compaction:get', owner);
          const serialized = JSON.stringify(state);
          if (active && serialized !== previous) callback(state);
          previous = serialized;
        } catch {
          // The panel's explicit load reports connectivity and authorization errors.
        } finally {
          checking = false;
        }
      };
      const timer = window.setInterval(() => void refresh(), 2000);
      return () => { active = false; window.clearInterval(timer); };
    },
  } satisfies import('../api/idleCompaction').IdleCompactionAPI,
  pensieve: {
    getState: async (): Promise<import('../api/pensieve').PensieveExperimentalState> => invoke('pensieve:getState',
      await waitForDesktopWindowAuthority('Open Pensieve in the Antimatter desktop window.')),
    setEnabled: async (enabled: boolean): Promise<import('../api/pensieve').PensieveExperimentalState> => invoke('pensieve:setEnabled',
      await waitForDesktopWindowAuthority('Open Pensieve in the Antimatter desktop window.'), enabled),
    onChanged: (callback: (state: import('../api/pensieve').PensieveExperimentalState) => void) => subscribe('pensieve:changed', callback),
  } satisfies import('../api/pensieve').PensieveExperimentalAPI,
  hag: hagControls,
  appearance: createAppearanceBridge(),
  // Being told a turn finished when the window is not in front of you. The desktop notification
  // is raised in main; the sound is played here, because only a page with a document can.
  notifications: notificationsBridge,
  achievements: achievementsBridge,
  voice: {
    get: () => invoke('voice:get'),
    configure: (settings: import('../api/voice').VoiceSettings) => invoke('voice:configure', settings),
    probe: () => invoke('voice:probe'),
    begin: (threadId: string) => invoke('voice:begin', threadId),
    end: (sessionId: string) => invoke('voice:end', sessionId),
    update: (sessionId: string, state: Partial<import('../api/voice').VoiceState>) => invoke('voice:update', sessionId, state),
    cancel: (sessionId: string, requestId: string) => invoke('voice:cancel', sessionId, requestId),
    transcribe: (sessionId: string, requestId: string, payload: { wavBase64: string; sampleRate: number }) => invoke('voice:transcribe', sessionId, requestId, payload),
    synthesize: (sessionId: string, requestId: string, text: string) => invoke('voice:synthesize', sessionId, requestId, text),
    synthesizeStream: (sessionId: string, requestId: string, text: string) => invoke('voice:synthesizeStream', sessionId, requestId, text),
    acknowledgeSpeechChunk: (sessionId: string, requestId: string, sequence: number) => invoke('voice:acknowledgeSpeechChunk', sessionId, requestId, sequence),
    onSpeechChunk: (callback: (chunk: import('../api/voice').VoiceSpeechEvent) => void) => subscribe('voice:speechChunk', callback),
    beginTranscription: (sessionId: string, requestId: string) => invoke('voice:beginTranscription', sessionId, requestId),
    appendTranscription: (sessionId: string, requestId: string, pcmBase64: string) => invoke('voice:appendTranscription', sessionId, requestId, pcmBase64),
    commitTranscription: (sessionId: string, requestId: string) => invoke('voice:commitTranscription', sessionId, requestId),
    clearTranscription: (sessionId: string, requestId: string) => invoke('voice:clearTranscription', sessionId, requestId),
    onTranscription: (callback: (event: import('../api/voice').VoiceTranscriptionEvent) => void) => subscribe('voice:transcription', callback),
    guide: (sessionId: string, runId: string, utteranceId: string, text: string) => invoke('voice:guide', sessionId, runId, utteranceId, text),
    onCommand: (callback: (command: import('../api/voice').VoiceCommand) => void) => subscribe('voice:command', callback),
    onState: (callback: (state: import('../api/voice').VoiceState) => void) => subscribe('voice:state', callback),
    onGuidance: (callback: (event: { threadId: string; runId: string; guidance: import('../api/voice').VoiceGuidance[] }) => void) => subscribe('voice:guidance', callback),
  },
  pullRequests: pullRequestsBridge,
  codeReview: codeReviewBridge,
  extensions: {
    catalog: catalogLocalSkills,
    importPlugin: importLocalPlugin,
    setPluginEnabled: setLocalPluginEnabled,
    readSkill: readLocalSkill,
  },
  avatar: {
    get: () => invoke('avatar:get', desktopWindowAuthority() ?? ''),
    update: (patch: { enabled?: boolean; kind?: 'atom' | 'robot' | 'cat' }) => {
      const authority = desktopWindowAuthority();
      if (!authority) return Promise.reject(new Error('Changing the desktop avatar requires the native Antimatter window.'));
      return invoke('avatar:update', patch, authority);
    },
  },
  // Inference sources
  providers: {
    migration: sourceMigration,
    list: (): Promise<PublicProviderConfig[]> => invoke('providers:list'),
    add: (config: ProviderConfig): Promise<PublicProviderConfig> => invoke('providers:add', config),
    remove: (id: string): Promise<boolean> => invoke('providers:delete', id),
    replaceCredential: (id: string, apiKey: string): Promise<PublicProviderConfig> =>
      invoke('providers:credential-replace', { id, apiKey }),
    declareModel: (sourceId: string, model: ModelDeclaration): Promise<PublicProviderConfig> =>
      invoke('providers:model-declare', sourceId, model),
    updateModel: (sourceId: string, modelId: string, patch: ModelMetadataPatch): Promise<PublicProviderConfig> =>
      invoke('providers:model-update', sourceId, modelId, patch),
    removeModel: (sourceId: string, modelId: string): Promise<PublicProviderConfig> =>
      invoke('providers:model-remove', sourceId, modelId),
    // The library's own arrangement, not something the source knows about.
    orderGet: (): Promise<{ order: string[] }> => invoke('library:order-get'),
    orderSet: (order: string[]): Promise<{ order: string[] }> => invoke('library:order-set', { order }),
    test: (id: string): Promise<ProbeResult> => invoke('providers:test', id),
    refresh: (id: string): Promise<ProbeResult> => invoke('providers:refresh', id),
    // Newly typed credentials travel to main once and are never returned through any provider DTO.
    probe: (options: { baseUrl: string; apiKey?: string; protocol?: WireProtocol }) =>
      invoke('providers:probe', options),
    storeInfo: () => invoke('providers:storeInfo'),
    /**
     * Whether this source can be sent a turn yet. Polled while a conversation is open, so that a
     * striped host still reading weights off two peers holds the composer shut instead of taking
     * the request, reaching for a peer that is not there, and aborting the whole load.
     */
    readiness: (id: string): Promise<SourceReadiness> => {
      const owner = desktopWindowAuthority();
      return owner ? invoke('providers:readiness', id, owner) : invoke('providers:readiness', id);
    },
  },

  /**
   * Reports a renderer failure. Fire-and-forget on purpose: the page is already broken, so
   * nothing here may wait on a reply.
   */
  reportError: (report: unknown) => send('renderer:error', report),

  // Profile preferences and read-only status for Impulse.
  impulse: {
    settings: async () => invoke('impulse:settings', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.')),
    setSettings: async (next: ImpulseSettings) =>
      invoke('impulse:set-settings', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.'), next),
    state: () => invoke('impulse:state'),
    journal: async (limit?: number) =>
      invoke('impulse:journal', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.'), limit),
    decision: async (id: string) =>
      invoke('impulse:decision', await waitForDesktopWindowAuthority('Open Impulse history in the Antimatter desktop window.'), id),
    notifications: async () => invoke('impulse:notifications', await waitForDesktopWindowAuthority()),
    setNotifications: async (enabled: boolean) =>
      invoke('impulse:set-notifications', await waitForDesktopWindowAuthority(), enabled),
    counters: () => invoke('impulse:counters'),
    previewBeat: async () => invoke('impulse:preview-beat', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.')),
    runBeat: async () => invoke('impulse:run-beat', await waitForDesktopWindowAuthority('Run the beat in the Antimatter desktop window.')),
    pollBeat: async (id: string) =>
      invoke('impulse:poll-beat', await waitForDesktopWindowAuthority('Run the beat in the Antimatter desktop window.'), id),
    schedule: async () => invoke('impulse:schedule', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.')),
    setSchedule: async (enabled: boolean) =>
      invoke('impulse:set-schedule', await waitForDesktopWindowAuthority('Open Impulse settings in the Antimatter desktop window.'), enabled),
    tick: () => invoke('impulse:tick'),
    publish: (input: unknown) => invoke('impulse:publish', input),
    forget: () => invoke('impulse:forget'),
  },
  whiteboard: {
    get: (threadId: string) => invoke('whiteboard:get', threadId),
    edit: (threadId: string, edits: unknown[]) => invoke('whiteboard:edit', threadId, edits),
    settings: () => invoke('whiteboard:settings'),
    setEnabled: (enabled: boolean) => invoke('whiteboard:set-enabled', enabled),
  },
  fileHistory: {
    settings: async () => invoke('file-history:settings', await waitForDesktopWindowAuthority('Open Settings in the Antimatter desktop window.')),
    setEnabled: async (enabled: boolean) => invoke('file-history:set-enabled', await waitForDesktopWindowAuthority('Open Settings in the Antimatter desktop window.'), enabled),
  },
  graphics: {
    settings: async () => invoke('graphics:settings', await waitForDesktopWindowAuthority('Open Graphics settings in the Antimatter desktop window.')),
    setEnabled: async (enabled: boolean) => invoke('graphics:set-enabled', await waitForDesktopWindowAuthority('Open Graphics settings in the Antimatter desktop window.'), enabled),
  },
  duplicateReads: {
    get: async () => invoke('chat-duplicate-reads:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (enabled: boolean) => invoke('chat-duplicate-reads:set', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), enabled),
  },
  repeatedCalls: {
    get: async () => invoke('chat-repeated-calls:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (next: GuardrailLimit) => invoke('chat-repeated-calls:set', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), next),
  },
  batchOverruns: {
    get: async () => invoke('chat-batch-overruns:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (next: GuardrailLimit) => invoke('chat-batch-overruns:set', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), next),
  },
  chatTurnBudget: {
    get: async () => invoke('chat-turn-budget:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (next: GuardrailLimit) => invoke('chat-turn-budget:set', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), next),
  },
  chatCompletionClaims: {
    get: async () => invoke('chat-completion-claims:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (next: GuardrailLimit) => invoke('chat-completion-claims:set',
      await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), next),
  },
  chatRecycledValidation: {
    get: async () => invoke('chat-recycled-validation:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (next: GuardrailLimit) => invoke('chat-recycled-validation:set',
      await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), next),
  },
  chatThinkingRetries: {
    get: async () => invoke('chat-thinking-retries:get', await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.')),
    set: async (key: ThinkingRetryKey, next: GuardrailLimit) => invoke('chat-thinking-retries:set',
      await waitForDesktopWindowAuthority('Open Guardrails in the Antimatter desktop window.'), key, next),
  },

  // Universes: the workbench the application is wearing. Built-ins plus installed expansions,
  // their layouts, their licences, and the generators they can call.
  universes: {
    list: installedUniverses,
    layout: saveWorkbenchLayout,
    entitlements: async () => (await installedUniverses()).map((entry) => entry.entitlement),
    installLicence: installUniverseLicence,
    removeLicence: removeUniverseLicence,
    ...movieQueue,
    adoptOneOff: adoptMovieOneOff,
  },

  ablationStudio: { choose: chooseAblationReport },

  movie: movieWorkbench,

  imageEditor: imageWorkbench,

  imageGeneration,

  audioEditor: audioWorkbench,
  audioGeneration,

  // The model chat opens on
  model: {
    get: (): Promise<{ providerId: string; modelId: string; workloadId?: string } | null> => invoke('model:get'),
    // `workloadId` launches one of the model's workloads; omitted uses the model's default.
    set: (providerId: string, modelId: string, workloadId?: string): Promise<{ providerId: string; modelId: string; workloadId?: string }> =>
      invoke('model:set', providerId, modelId, workloadId),
  },

  // What local engines are currently holding in memory, and freeing it.
  residency: {
    list: (): Promise<SourceResidency[]> => invoke('residency:list'),
    unload: (sourceId: string, modelId: string): Promise<void> =>
      invoke('residency:unload', sourceId, modelId),
  },

  // How a turn is run, rather than which model runs it. Main normalizes whatever is sent.
  developer: {
    windowScreenshotAvailable: async (): Promise<boolean> => {
      const owner = await waitForDesktopWindowAuthority();
      return owner ? invoke('window-screenshot:availability', owner) : false;
    },
    screenScreenshotAvailable: async (): Promise<boolean> => {
      const owner = await waitForDesktopWindowAuthority();
      return owner ? invoke('screen-screenshot:availability', owner) : false;
    },
    namedScreenshotAvailable: async (): Promise<boolean> => {
      const owner = await waitForDesktopWindowAuthority();
      return owner ? invoke('named-screenshot:availability', owner) : false;
    },
    getScreenCapture: async (): Promise<DeveloperSettings['screenCapture']> =>
      invoke('screen-capture-permission:get', await waitForDesktopWindowAuthority()),
    setScreenCapture: async (next: DeveloperSettings['screenCapture']): Promise<DeveloperSettings['screenCapture']> =>
      invoke('screen-capture-permission:set', await waitForDesktopWindowAuthority(), next.withoutAsking),
    getMachineWide: async (): Promise<DeveloperSettings['machineWide']> =>
      invoke('machine-wide-commands:get', await waitForDesktopWindowAuthority()),
    setMachineWide: async (next: DeveloperSettings['machineWide']): Promise<DeveloperSettings['machineWide']> =>
      invoke('machine-wide-commands:set', await waitForDesktopWindowAuthority(), next.withoutAsking),
    getAutoContinue: async (): Promise<DeveloperSettings['autoContinue']> =>
      invoke('chat-auto-continue:get', await waitForDesktopWindowAuthority()),
    setAutoContinue: async (next: DeveloperSettings['autoContinue']): Promise<DeveloperSettings['autoContinue']> =>
      invoke('chat-auto-continue:set', await waitForDesktopWindowAuthority(), next),
    get: (): Promise<DeveloperSettings> => invoke('developer:get'),
    set: (next: DeveloperSettings): Promise<DeveloperSettings> => invoke('developer:set', next),
  },

  /**
   * Prompt Studio's saved prompts. Every call returns the whole library as main stored it, so the
   * editor never has to guess what a write did; main validates and orders, the renderer renders.
   */
  promptLibrary: {
    migration: promptLibraryMigration,
    get: (): Promise<PromptLibrary> => invoke(PROMPT_LIBRARY_IPC.get),
    save: (entry: PromptEntryInput): Promise<PromptLibrary> => invoke(PROMPT_LIBRARY_IPC.save, entry),
    remove: (id: string): Promise<PromptLibrary> => invoke(PROMPT_LIBRARY_IPC.remove, id),
    reinterpret: (request: ReinterpretRequest): Promise<ReinterpretResult> => invoke(PROMPT_LIBRARY_IPC.reinterpret, request),
  } satisfies PromptLibraryAPI,
  /**
   * The Vault. `save` is the only call that carries a secret, and it carries it inward: no call
   * here returns one, so the Settings page can list and manage credentials it cannot read.
   */
  vault: vaultSettings,
  workloads: {
    list: () => invoke('workloads:list'),
    download: (id: string) => invoke('workloads:download', id),
    configure: (id: string, peers: string[]) => invoke('workloads:configure', id, peers),
  },
  setup: {
    get: () => invoke('setup:get'),
    updateAssistant: (patch: Partial<import('../api/setup').AssistantSettings>) => invoke('setup:assistant', patch),
    complete: () => invoke('setup:complete'),
    onChanged: (callback: (state: import('../api/setup').SetupState) => void) => subscribe('setup:changed', callback),
  },

  // Notes kept between conversations, and a project's own instructions. A target names another
  // project with notes to look at; without one, the page shows the tools' own workspace.
  memory: {
    state: (target?: MemoryPageTarget): Promise<MemoryPageState> => invoke('memory:state', target ?? {}),
    setSettings: (patch: Partial<MemorySettings>): Promise<MemorySettings> => invoke('memory:settings', patch),
    save: (target: MemoryPageTarget, scope: MemoryScope, note: { id?: string; name: string; description: string; content: string }): Promise<MemoryNote> =>
      invoke('memory:save', target, scope, note),
    remove: (target: MemoryPageTarget, scope: MemoryScope, id: string): Promise<boolean> =>
      invoke('memory:remove', target, scope, id),
    openFolder: (target: MemoryPageTarget, scope: MemoryScope): Promise<void> => {
      const authority = desktopWindowAuthority();
      if (!authority) return Promise.reject(new Error('Opening a Memory folder requires the native Antimatter window.'));
      return invoke('memory:open-folder', target, scope, authority);
    },
    openInstructions: (target: MemoryPageTarget, path: string): Promise<void> => {
      const authority = desktopWindowAuthority();
      if (!authority) return Promise.reject(new Error('Opening project instructions requires the native Antimatter window.'));
      return invoke('memory:open-instructions', target, path, authority);
    },
  },

  // Who Antimatter is talking to: a name to use, and whatever they want it to know about them.
  user: {
    get: (): Promise<Person> => invoke('user:get'),
    set: (patch: Partial<Person>): Promise<Person> => invoke('user:set', patch),
  },

  // Chat
  chat: {
    complete: completeLocalChat,
    startStream: streamLocalChat,
    startAvatarStream: streamAvatarChat,
    remoteTurns: readRemoteDesktopTurns,
    /** Stops a turn in flight. Returns false when it had already finished. */
    cancel: (runId: string, remote?: RemoteDesktopTurnIdentity) =>
      remote ? stopRemoteDesktopTurn(runId, remote) : cancelLocalChat(runId),
    /** Queues a note for the running turn. `now` cuts the current generation short. */
    steer: (runId: string, note: string, now = false, target?: string | RemoteDesktopSteeringIdentity) =>
      typeof target === 'object' ? steerRemoteDesktopTurn(runId, target, now ? 'send' : 'queue', now ? '' : note)
        : steerLocalChat(runId, note, now, target),
    unsteer: (runId: string, target: string | RemoteDesktopSteeringIdentity) =>
      typeof target === 'object' ? steerRemoteDesktopTurn(runId, target, 'cancel') : cancelLocalSteering(runId, target),
    /**
     * Changes the permissions of a turn already in flight, so the next tool call it makes is
     * gated on the new mode. Returns false when the turn had already finished.
     */
    setAccess: setLocalChatAccess,
  },

  // Tool calls the model makes during a chat
  tools: {
    approve: approveLocalTool,
    /**
     * Answers a question the model asked mid-turn. Resolves false when nothing is waiting under
     * that id any more — the turn ended, or another window answered first — which is the card's
     * cue to say so rather than look as though it worked.
     */
    answer: answerLocalQuestion,
  },

  // MCP tool servers
  mcp: {
    list: async () => invoke('mcp:list', await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    connect: async (id: string) => invoke('mcp:connect', id, await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    disconnect: async (id: string) => invoke('mcp:disconnect', id, await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    connectEnabled: async () => invoke('mcp:connectEnabled', await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    refresh: async (id: string) => invoke('mcp:refresh', id, await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    setEnabled: async (id: string, enabled: boolean) =>
      invoke('mcp:setEnabled', id, enabled, await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    setToolEnabled: async (id: string, toolName: string, enabled: boolean) =>
      invoke('mcp:setToolEnabled', id, toolName, enabled, await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
    call: (id: string, toolName: string, args: Record<string, unknown>) =>
      invoke('mcp:call', id, toolName, args),
    workspace: () => invoke('mcp:workspace'),
    /** The directory in use, and whether anyone chose it. Writes are refused until they have. */
    workspaceState: (threadId?: string) => invoke('mcp:workspaceState', threadId),
    confirmWorkspace,
    setWorkspace: (directory: string | null, confirmed = true) =>
      invoke('mcp:setWorkspace', directory, confirmed),
    storeInfo: async () => invoke('mcp:storeInfo', await waitForDesktopWindowAuthority('Open Tools in the Antimatter desktop window.')),
  },

  // Symphony orchestrator
  orchestrator: {
    start: async () => invoke('orchestrator:start',
      await waitForDesktopWindowAuthority('Open Pipeline in the Antimatter desktop window.')),
    stop: async () => invoke('orchestrator:stop',
      await waitForDesktopWindowAuthority('Open Pipeline in the Antimatter desktop window.')),
    /** Runs one poll tick immediately instead of waiting for the cadence. */
    tick: async () => invoke('orchestrator:tick',
      await waitForDesktopWindowAuthority('Open Pipeline in the Antimatter desktop window.')),
    snapshot: () => invoke('orchestrator:snapshot'),
    /** Inspects WORKFLOW.md in the active conversation’s confirmed workspace. */
    workflow: () => invoke('orchestrator:workflow'),
    plan: () => invoke('orchestrator:plan'),
    linearPlan: async () => invoke('orchestrator:linear-plan',
      await waitForDesktopWindowAuthority('Open Pipeline in the Antimatter desktop window.')),
    snitchPlan: async () => invoke('orchestrator:snitch-plan',
      await waitForDesktopWindowAuthority('Open Pipeline in the Antimatter desktop window.')),
  },

  // Snitch: projects, issues and requests, plus the one-click fix pipeline
  goetic: {
    config: async () => invoke('goetic:config', await goeticAuthority()),
    connect: async (update: { url?: string; token?: string | null }) => invoke('goetic:connect', update, await goeticAuthority()),
    identity: async () => invoke('goetic:identity', await goeticAuthority()),
    universes: async () => invoke('goetic:universes', await goeticAuthority()),
    board: async (universeId: string, boardId: string, archived: 'exclude' | 'include' | 'only') =>
      invoke('goetic:board', universeId, boardId, archived, await goeticAuthority()),
    history: async (universeId: string, boardId: string, cardId: string) =>
      invoke('goetic:history', universeId, boardId, cardId, await goeticAuthority()),
    createCard: async (universeId: string, boardId: string, draft: unknown) =>
      invoke('goetic:createCard', universeId, boardId, draft, await goeticAuthority()),
    updateCard: async (universeId: string, boardId: string, cardId: string, revision: number, patch: unknown) =>
      invoke('goetic:updateCard', universeId, boardId, cardId, revision, patch, await goeticAuthority()),
    moveCard: async (
      universeId: string,
      boardId: string,
      cardId: string,
      revision: number,
      stage: number,
      handoff: string,
      evidence?: string
    ) => invoke('goetic:moveCard', universeId, boardId, cardId, revision, stage, handoff, evidence, await goeticAuthority()),
    setArchived: async (universeId: string, boardId: string, cardId: string, revision: number, archived: boolean) =>
      invoke('goetic:setArchived', universeId, boardId, cardId, revision, archived, await goeticAuthority()),
  },
  snitch: {
    ...snitchRecords,
    setRoot: (root: string | null) => invoke('snitch:setRoot', root),
    createProject: (name: string, repo?: string | null) => invoke('snitch:createProject', name, repo),
    deleteProject: (name: string) => invoke('snitch:deleteProject', name),
    updateProject: (name: string, patch: unknown) => invoke('snitch:updateProject', name, patch),
    deleteItems: (name: string, itemIds: string[]) => invoke('snitch:deleteItems', name, itemIds),
    setStatus: (name: string, itemIds: string[], status: string) =>
      invoke('snitch:setStatus', name, itemIds, status),
    setRelease: (name: string, itemIds: string[], releaseId: string | null) =>
      invoke('snitch:setRelease', name, itemIds, releaseId),
    addRelease: (name: string, releaseName: string) => invoke('snitch:addRelease', name, releaseName),
    updateRelease: (name: string, release: unknown) => invoke('snitch:updateRelease', name, release),
    deleteRelease: (name: string, releaseId: string) => invoke('snitch:deleteRelease', name, releaseId),
    /** Queues the item for an unattended fix, then a QA pass. */
    fix: (name: string, itemId: string) => invoke('snitch:fix', name, itemId),
    cancel: (name: string, itemId: string) => invoke('snitch:cancel', name, itemId),
    acknowledge: (name: string, itemId: string) => invoke('snitch:acknowledge', name, itemId),
  },

  // Conversations, kept between runs: threads, selection, pins and unsent drafts
  chatImports: chatImportsBridge,
  profileMigration,
  toolGrants: {
    state: async () => invoke<ToolGrantsState>('tool-grants:state', await waitForDesktopWindowAuthority()),
    async choose(): Promise<ToolGrantsState | null> {
      const authority = await waitForDesktopWindowAuthority();
      const receipt = await invoke<string>('tool-grants:choose', authority);
      const deadline = performance.now() + 300000;
      while (performance.now() < deadline) {
        const result = await invoke<{ done: boolean; root: ToolGrantsState | null }>('tool-grants:poll', authority, receipt);
        if (result.done) return result.root;
        await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
      }
      throw new Error('The folder chooser expired. Choose the folder again.');
    },
    revoke: async (path) => invoke<ToolGrantsState>('tool-grants:revoke', await waitForDesktopWindowAuthority(), path),
    revokeAll: async () => invoke<ToolGrantsState>('tool-grants:revoke-all', await waitForDesktopWindowAuthority()),
    async setOutsideEnabled(enabled) {
      const [authority, page] = await Promise.all([waitForDesktopWindowAuthority(), registerDesktopPage()]);
      if (!page) throw new Error('Changing the folder boundary requires the current desktop Chat.');
      return invoke<ToolGrantsState>('tool-grants:outside', authority, page, enabled);
    },
    onChanged: (callback) => subscribe('tool-grants:changed', callback),
  },
  conversations: {
    load: loadChatConversations,
    removeTranscript: (threadId: string) => invoke('conversations:removeTranscript', threadId),
    save: saveChatConversations,
    checkpoint: (patch) => checkpointConversations(patch, async () => {
      const page = await registerDesktopPage();
      const owner = desktopWindowAuthority();
      return owner && page ? { owner, page } : undefined;
    }, scheduleWorkspaceReadArchive),
    historicalToolText: readHistoricalToolText,
    archiveCheckpoint: scheduleWorkspaceReadArchive,
    info: () => invoke('conversations:info'),
  },
  chatCoordination: {
    state: async (threadId: string) => invoke('chat-coordination:state', await waitForDesktopWindowAuthority(), threadId),
    connect: async (threadId: string, peerId: string) => invoke('chat-coordination:connect', await waitForDesktopWindowAuthority(), threadId, peerId),
    disconnect: async (threadId: string, peerId: string) => invoke('chat-coordination:disconnect', await waitForDesktopWindowAuthority(), threadId, peerId),
    dismiss: async (threadId: string, messageId: string) => invoke('chat-coordination:dismiss', await waitForDesktopWindowAuthority(), threadId, messageId),
    onChanged: (callback: (event: { threadIds: string[] }) => void) => subscribe('chat-coordination:changed', callback),
  },
  botChat: {
    state: async () => invoke('bot-chat:state', await waitForDesktopWindowAuthority()),
    configure: async (settings: { enabled: boolean }) => invoke('bot-chat:configure', await waitForDesktopWindowAuthority(), settings),
    createChannel: async (input: import('../api/botChat').BotChatChannelInput) =>
      invoke('bot-chat:create-channel', await waitForDesktopWindowAuthority(), input),
    updateChannel: async (channelId: string, patch: import('../api/botChat').BotChatChannelPatch) =>
      invoke('bot-chat:update-channel', await waitForDesktopWindowAuthority(), channelId, patch),
    read: async (channelId: string, options?: import('../api/botChat').BotChatReadOptions) =>
      invoke('bot-chat:read', await waitForDesktopWindowAuthority(), channelId, options),
    post: async (channelId: string, input: import('../api/botChat').BotChatHumanPost) =>
      invoke('bot-chat:post-human', await waitForDesktopWindowAuthority(), channelId, input),
    moderate: async (channelId: string, messageId: string, reason?: string) =>
      invoke('bot-chat:moderate', await waitForDesktopWindowAuthority(), channelId, { messageId, reason }),
    onChanged: (callback: (event: import('../api/botChat').BotChatChange) => void) => subscribeBotChatChanges(callback, desktopWindowAuthority),
  },
  modelRuntimeProfiles: {
    state: async (sourceId: string, modelId: string) => invoke('model-runtime-profiles:state', sourceId, modelId,
      await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    capture: async (sourceId: string, modelId: string) => invoke('model-runtime-profiles:capture', sourceId, modelId,
      await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    previewApply: async (sourceId: string, modelId: string, profileId: string) => invoke('model-runtime-profiles:preview-apply', sourceId, modelId, profileId,
      await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    manageSaved: async (sourceId: string, modelId: string, profileId: string, action: 'copy' | 'update' | 'remove',
                        patch: import('../api/modelRuntimeProfiles').ModelRuntimeProfilePatch | null, revision: string) =>
      invoke('model-runtime-profiles:manage', sourceId, modelId, profileId, action, patch, revision,
        await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    updateAllocation: async (sourceId: string, modelId: string, profileId: string, allocation: { contextTokens: number; parallel: number }, revision: string) =>
      invoke('model-runtime-profiles:update-allocation', sourceId, modelId, profileId, allocation, revision,
        await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    confirmApply: async (sourceId: string, modelId: string, profileId: string, confirmation: string) => invoke('model-runtime-profiles:confirm-apply', sourceId, modelId, profileId, confirmation,
      await waitForDesktopWindowAuthority('Open Engine profiles in the Antimatter desktop window.')),
    copy: (sourceId: string, modelId: string, profileId: string) => invoke('model-runtime-profiles:copy', sourceId, modelId, profileId),
    remove: (sourceId: string, modelId: string, profileId: string) => invoke('model-runtime-profiles:remove', sourceId, modelId, profileId),
    update: (sourceId: string, modelId: string, profileId: string, patch: import('../api/modelRuntimeProfiles').ModelRuntimeProfilePatch) => invoke('model-runtime-profiles:update', sourceId, modelId, profileId, patch),
    apply: (sourceId: string, modelId: string, profileId: string) => invoke('model-runtime-profiles:apply', sourceId, modelId, profileId),
    onChanged: (callback: (event: { sourceId: string; modelId: string }) => void) => subscribe('model-runtime-profiles:changed', callback),
  },

  // Remote host controls. Pairing text stays in main. The renderer receives opaque QR pixels, or
  // sends it straight to the clipboard after an explicit Copy action.
  remote: {
    state: async () => invoke(REMOTE_IPC.state, await remoteAuthority()),
    configure: async (patch: { enabled?: boolean; address?: string | null; port?: number; keepAwake?: boolean }) =>
      invoke(REMOTE_IPC.configure, await remoteAuthority(), patch),
    createPairingOffer: async () => invoke(REMOTE_IPC.createPairingOffer, await remoteAuthority()),
    copyPairingCode: async (offerId: string) => invoke(REMOTE_IPC.copyPairingCode, await remoteAuthority(), offerId),
    pairingOfferActive: async (offerId: string) => invoke(REMOTE_IPC.pairingOfferActive, await remoteAuthority(), offerId),
    cancelPairingOffer: async (offerId: string) => invoke(REMOTE_IPC.cancelPairingOffer, await remoteAuthority(), offerId),
    revokeDevice: async (deviceId: string) => invoke(REMOTE_IPC.revokeDevice, await remoteAuthority(), deviceId),
  },

  // Carbon activity for the conversation's export badge.
  carbon: {
    list: (limit?: number) => invoke('carbon:list', limit),
    read: (path: string) => invoke('carbon:read', path),
    location: () => invoke('carbon:location'),
    forThread: (threadId: string) => invoke('carbon:forThread', threadId),
    async export(threadId: string) {
      const authority = desktopWindowAuthority();
      if (!authority) return { saved: false, reason: 'Carbon export requires the main Antimatter window.' };
      const { receipt, reason } = await invoke<{ receipt: string | null; reason?: string }>('carbon:export', threadId, authority);
      if (!receipt) return { saved: false, reason };
      const deadline = performance.now() + 300000;
      while (performance.now() < deadline) {
        const result = await invoke<{ done: boolean; saved: boolean; path?: string }>('carbon:poll-export', receipt, authority);
        if (result.done) return { saved: result.saved, path: result.path };
        await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
      }
      throw new Error('The Save As dialog expired. Open it again to export the Carbon.');
    },
  },

  // Agents, and the queue of work they are given
  agents: {
    list: async () => {
      const agents = await invoke<AgentDefinition[]>('agents:list', await agentAuthority());
      return agents.sort((left, right) => left.name.localeCompare(right.name));
    },
    /** Tells the runner which source chat is using, for agents that pin none of their own. */
    useSource: (providerId: string, model: string) => invoke('agents:useSource', providerId, model),
    save: async (definition: AgentDefinition) => invoke<AgentDefinition>('agents:save', await agentAuthority(), definition),
    previewImport: async (name: string, yaml: string) =>
      invoke<AgentDefinition>('agents:previewImport', await agentAuthority(), name, yaml),
    remove: async (id: string, revision?: string) => invoke<void>('agents:remove', await agentAuthority(), id, revision ?? null),
    location: async () => invoke<string>('agents:location', await agentAuthority()),
    tasks: async () => {
      const tasks = await invoke<AgentTask[]>('agents:tasks', await agentAuthority());
      const rank = (task: AgentTask) => task.state === 'running' ? 0 : task.state === 'queued' ? 1 : 2;
      return tasks.sort((left, right) => rank(left) - rank(right) || right.createdAt - left.createdAt);
    },
    counts: async () => invoke('agents:counts', await agentAuthority()),
    /** Who is working, whether anything is running, and the totals. One call per refresh. */
    activity: async () => invoke('agents:activity', await agentAuthority()),
    dispatch: async (task, choice) => invoke('agents:dispatch', await agentAuthority(), task, choice ?? null),
    /** Lets the main model choose the agent, then queues the work for it. */
    route: async (text: string, workspace?: string | null) => invoke('agents:route', await agentAuthority(), text, workspace ?? null),
    cancelTask: async (taskId: string) => invoke('agents:cancelTask', await agentAuthority(), taskId),
    setSchedulePaused: async (taskId: string, paused: boolean) => invoke('agents:setSchedulePaused', await agentAuthority(), taskId, paused),
    reschedule: async (taskId: string, change: unknown) => invoke('agents:reschedule', await agentAuthority(), taskId, change),
    runTranscript: async (carbonId: string) => invoke('agents:runTranscript', await agentAuthority(), carbonId),
    sendMessage: async (taskId: string, message: string, interrupt?: boolean) =>
      invoke('agents:sendMessage', await agentAuthority(), taskId, message, interrupt === true),
    removeTask: async (taskId: string) => invoke('agents:removeTask', await agentAuthority(), taskId),
    /** The carbon behind a run, which is how you open a session after the fact. */
    session: async (taskId: string) => invoke('agents:session', await agentAuthority(), taskId),
  },

  // Files a conversation wrote, opened from the list beside the transcript.
  outputs: {
    open: async (threadId: string, path: string, receipt: string): Promise<ConversationOutputOpen> =>
      invoke('outputs:open', await waitForDesktopWindowAuthority('Open conversation outputs in the Antimatter desktop window.'),
        threadId, path, receipt),
  },

  /**
   * Preview: what the conversation is showing.
   *
   * Images are fetched by path when something is about to draw one, never carried in the
   * transcript. Pages live in a view the main process owns and lays over the pane, so the
   * renderer sends it the rectangle it ended up with and drives it from there.
   */
  preview: {
    image: previewImage,
    ...previewPage,
  },

  // The coding environment: files, running, and the debugger
  environment: {
    ...editorFiles,
    /** False when the file changed underneath us, so saving can ask before overwriting. */

    /** A guess at how to run this file, shown in the toolbar where it can be corrected. */
    suggestCommand: suggestCodeCommand,
    run: runCodeCommand,
    runState: nilRunState,
    input: writeNilTerminal,
    resize: resizeNilTerminal,
    stop: stopNilRun,

    debuggable: codeFileDebuggable,
    debugStart: debugJavaScript,
    debugState: currentDebugState,
    debugBreakpoints,
    resume: resumeNilDebug,
    pause: pauseNilDebug,
    selectFrame: selectNilFrame,
    stepOver: stepOverNilDebug,
    stepInto: stepIntoNilDebug,
    stepOut: stepOutNilDebug,
    evaluate: evaluateNilDebug,
    debugStop: stopNilDebug,
  },

  nilProject: {
    describe: describeNilProject,
    create: createNilProject,
    check: checkNilProject,
    build: buildNilProject,
    run: runNilProject,
    debug: debugNilProject,
  },

  // Shared NIL Framework language services (legacy API name retained).
  ny: {
    status: () => invoke('ny:status'),
    restart: () => invoke('ny:restart'),
    chooseSdk: async () => {
      const authority = await waitForDesktopWindowAuthority('Choosing a NIL SDK requires the Antimatter desktop window.');
      const receipt = await invoke<string>('ny:chooseSdk', authority);
      const deadline = performance.now() + 300000;
      while (performance.now() < deadline) {
        const result = await invoke<{ done: boolean; root: import('../api/ny').NyStatus | null }>('ny:pollSdk', authority, receipt);
        if (result.done) return result.root;
        await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
      }
      throw new Error('The NIL SDK folder chooser expired. Choose a folder again.');
    },
    completion: (document: import('../api/ny').NyDocument) => queryNilLanguage('completion', document),
    hover: (document: import('../api/ny').NyDocument) => queryNilLanguage('hover', document),
    symbols: (document: import('../api/ny').NyDocument) => queryNilLanguage('symbols', document),
    inspectNil: inspectNilModule,
    definition: (document: import('../api/ny').NyDocument) => queryNilLanguage('definition', document),
    diagnostics: (document: import('../api/ny').NyDocument) => queryNilLanguage('diagnostics', document),
    check: checkNilProject,
    build: (path: string) => buildNilProject(path, 'vm'),
    run: (path: string) => runNilProject(path, 'vm'),
    cancel: cancelNilProject,
    createProject: (name: string) => invoke('ny:createProject', name),
  },

  // ADR 0001: the per-model half of the old `profiles:` prefix. `resolve` and
  // `setDefaultSettings` act on the default workload, which is what a single override was.
  modelWorkloads: {
    requestSettingsOnly: true,
    onChanged: (callback: (change: { providerId: string; modelId: string; selectionChanged?: boolean }) => void) =>
      subscribe('model-workloads:changed', callback),
    activate: (providerId: string, modelId: string, workloadId?: string) =>
      invoke('model-workloads:activate', providerId, modelId, workloadId),
    previewEngineActivation: async (providerId: string, modelId: string, workloadId: string) =>
      invoke('model-workloads:preview-engine-activation', providerId, modelId, workloadId,
        await waitForDesktopWindowAuthority('Use linked Engine profiles in the Antimatter desktop window.')),
    confirmEngineActivation: async (providerId: string, modelId: string, workloadId: string, confirmation: string) =>
      invoke('model-workloads:confirm-engine-activation', providerId, modelId, workloadId, confirmation,
        await waitForDesktopWindowAuthority('Use linked Engine profiles in the Antimatter desktop window.')),
    resolve: (providerId: string, modelId: string, workloadId?: string) => invoke('model-workloads:resolve', providerId, modelId, workloadId),
    setDefaultSettings: (providerId: string, modelId: string, patch: unknown) =>
      invoke('model-workloads:setDefaultSettings', providerId, modelId, patch),
    setThinking: (providerId: string, modelId: string, workloadId: string | undefined, level: ThinkingLevel) =>
      invoke('model-workloads:setThinking', providerId, modelId, workloadId, level),
    storeInfo: () => invoke('model-workloads:storeInfo'),
    list: (providerId: string, modelId: string) => invoke('model-workloads:list', providerId, modelId),
    create: async (providerId: string, modelId: string, input: import('../api/modelWorkloads').ModelWorkloadEdit & { name: string }) =>
      invoke('model-workloads:create', providerId, modelId, input, ...(Object.hasOwn(input, 'runtimeProfileId')
        ? [await waitForDesktopWindowAuthority('Link Engine profiles in the Antimatter desktop window.')] : [])),
    update: async (providerId: string, modelId: string, id: string, patch: import('../api/modelWorkloads').ModelWorkloadEdit) =>
      invoke('model-workloads:update', providerId, modelId, id, patch, ...(Object.hasOwn(patch, 'runtimeProfileId')
        ? [await waitForDesktopWindowAuthority('Link Engine profiles in the Antimatter desktop window.')] : [])),
    remove: (providerId: string, modelId: string, id: string) =>
      invoke('model-workloads:remove', providerId, modelId, id),
    setDefault: (providerId: string, modelId: string, id: string) =>
      invoke('model-workloads:setDefault', providerId, modelId, id),
  },

  // ADR 0001 stage 4: the boxes a workload may declare, read from the recipes that name them.
  nodes: {
    list: listInferenceNodes,
    storeInfo: () => invoke('nodes:storeInfo'),
  },

  nodeAgent: inferenceNodes,

  // Terminal sessions. The pty lives in the main process; this is just the wire to it.
  terminal: terminalBridge,

  // System vitals for the monitor panel. Polled, so a closed panel costs nothing.
  vitals: {
    sample: () => invoke('vitals:sample'),
  },

  // Where a loaded checkpoint is resident, for the inference debug overlay. Polled on the same
  // terms: an overlay that is closed stops asking.
  deviceMemory: {
    sample: () => invoke('device-memory:sample'),
  },

  // Installed font families, for the Appearance panel's pickers.
  systemFonts: {
    list: async () => {
      const deadline = performance.now() + 6000;
      do {
        const result = await invoke<{ done: false } | { done: true; families: SystemFontFamily[] }>('fonts:list');
        if (result.done) return result.families.sort((a, b) => a.family.localeCompare(b.family));
        await new Promise<void>((resolve) => window.setTimeout(resolve, 100));
      } while (performance.now() < deadline);
      return [];
    },
  },

  // Model Hub: Hugging Face search, downloads, and the token. The token itself never comes back.
  hub: {
    state: () => {
      const authority = desktopWindowAuthority();
      return authority ? invoke('hub:state', authority) : invoke('hub:state');
    },
    search: (query: unknown) => invoke('hub:search', query),
    model: (repoId: string) => invoke('hub:model', repoId),
    downloads: () => invoke('hub:downloads'),
    download: (input: { repoId: string; revision: string; variantKey: string }) => changeHubDownloads('hub:download', input),
    pause: (id: string) => changeHubDownloads('hub:pause', id),
    resume: (id: string) => changeHubDownloads('hub:resume', id),
    cancel: (id: string) => changeHubDownloads('hub:cancel', id),
    remove: (id: string, deleteFiles: boolean) => changeHubDownloads('hub:remove', id, deleteFiles),
    reregister: (id: string) => invoke('hub:reregister', id),
    setToken: (token: string | null) => invoke('hub:setToken', token),
    importToken: () => invoke('hub:importToken'),
    whoami: () => invoke('hub:whoami'),
    async chooseRoot(): Promise<HubRootState | null> {
      const authority = desktopWindowAuthority();
      if (!authority) throw new Error('Changing the model download folder requires the native Antimatter window.');
      const receipt = await invoke<string>('hub:choose-root', authority);
      const deadline = performance.now() + 300000;
      while (performance.now() < deadline) {
        const result = await invoke<{ done: boolean; root: HubRootState | null }>('hub:poll-root', authority, receipt);
        if (result.done) {
          if (result.root) window.dispatchEvent(new Event('antimatter:hub-root-changed'));
          return result.root;
        }
        await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
      }
      throw new Error('The folder chooser expired. Choose the model download folder again.');
    },
    async resetRoot(): Promise<HubRootState> {
      const authority = desktopWindowAuthority();
      if (!authority) throw new Error('Changing the model download folder requires the native Antimatter window.');
      const root = await invoke<HubRootState>('hub:default-root', authority);
      window.dispatchEvent(new Event('antimatter:hub-root-changed'));
      return root;
    },
  },

  // Updates from the configured release feed
  updates: desktopUpdates,

  // Local beholdd server
  beholdd: {
    info: () => invoke('beholdd:info'),
    status: () => invoke('beholdd:status'),
    start: (options: { configPath?: string; host?: string; port?: number }) =>
      invoke('beholdd:start', options),
    restart: (options: { configPath?: string; host?: string; port?: number }) =>
      invoke('beholdd:restart', options),
    stop: () => invoke('beholdd:stop'),
  },

  // The app-owned inference servers as one list, so a wedged engine can be recovered without
  // guessing which model selection happens to own the port.
  inferencePlayground,
  inferenceServers: {
    bundledControlsOnly: true,
    list: () => invoke('inference-servers:list'),
    start: (id: import('../api/inferenceServers').InferenceServerId) =>
      invoke('inference-servers:start', id),
    stop: (id: import('../api/inferenceServers').InferenceServerId, options?: { force?: boolean }) =>
      invoke('inference-servers:stop', id, options),
    restart: (id: import('../api/inferenceServers').InferenceServerId, options?: { force?: boolean }) =>
      invoke('inference-servers:restart', id, options),
  },

  // Workspace
  workspace: {
    chooseDirectory: chooseWorkspace,
    setDirectory: bindWorkspace,
    chooseFile: chooseWorkspaceFile,
  },

  // The recovery shell: the fallback page the window becomes when the normal UI is down. Its
  // state machine lives in the main process and is driven one line at a time from here.
  recovery: {
    state: () => invoke('recovery:state'),
    send: (line: string): Promise<{ ok: boolean; content?: string }> => invoke('recovery:send', line),
    approve: (approvalId: string, allowed: boolean): Promise<boolean> =>
      invoke('recovery:approve', approvalId, allowed),
    cancel: (): Promise<boolean> => invoke('recovery:cancel'),
  },

  // About window
  about: {
    open: openAboutWindow,
    close: closeAboutWindow,
    openSupport: openAboutSupport,
    info: aboutInfo,
  },

  // Listen for stream data coming from main process
  onStreamData: (callback: (data: { id: string; content: string }) => void) =>
    subscribe('chat:stream-data', callback),
  onInferenceMetrics: (callback: (data: { id: string; round: number; providerId: string; model: string; metrics: import('../api/types').InferenceMetrics }) => void) =>
    subscribe('chat:metrics', callback),

  // The model's thinking, which is not its answer and does not belong in the transcript. On a
  // reasoning model this is most of the turn, and the only evidence for minutes that it is working.
  onReasoning: (callback: (data: { id: string; content: string }) => void) =>
    subscribe('chat:reasoning', callback),

  // Which carbon a conversation is being written to.
  onChatCarbon: (callback: (event: { threadId: string; id: string; path: string }) => void) =>
    subscribe('chat:carbon', callback),

  onRemoteTurnsChanged: observeRemoteDesktopTurns,

  onChatGuidance: (callback: (event: { threadId: string; runId: string; responseMessageId: string; guidance: import('../api/typedGuidance').TypedGuidance[] }) => void) =>
    subscribe('chat:guidance', callback),

  // A queued steer was taken up by the model.
  onChatSteered: (callback: (event: { id: string; note: string; at: number }) => void) =>
    subscribe('chat:steered', callback),

  // The source is alive but has produced nothing yet — a keepalive, or a frame with no content.
  // A note says why, when the source was specific about it: a cold model still reading its weights.
  onChatAlive: (
    callback: (beat: { id: string; at: number; note?: { label: string; model?: string; seconds?: number } }) => void
  ) => subscribe('chat:alive', callback),

  // The turn is holding for the agents it started, or has stopped holding.
  onChatWaiting: (callback: (event: { id: string; waiting: boolean; at: number }) => void) =>
    subscribe('chat:waiting', callback),

  // Listen for tool activity and permission prompts
  onToolActivity: (callback) => subscribe('tools:activity', callback),
  /** A tool has something to show: an image it made, or a page it opened. */
  onPreview: (callback) => subscribe('preview:show', callback),
  /** Where the previewed page has got to: loading, loaded, or failed. */
  onPreviewPage: observePreviewPage,
  /** The native page was destroyed before the main window moved into the tray. */
  onPreviewDismissed: (callback: () => void) => {
    const unsubscribe = subscribe('preview:dismissed', callback);
    window.addEventListener('antimatter:preview-dismissed', callback);
    return () => {
      unsubscribe();
      window.removeEventListener('antimatter:preview-dismissed', callback);
    };
  },
  onToolApproval: (callback) => subscribe('tools:approval-request', callback),
  /**
   * The model has asked the person something and is waiting.
   *
   * Only the nudge. The question itself arrives as ordinary tool activity, which is what draws
   * the card and what rebuilds it after a reload; this event exists so a notice can appear when
   * the answer is wanted and the conversation is not what the person is looking at.
   */
  onQuestionWaiting: (callback) => subscribe('ask:waiting', callback),
  /** That question is no longer waiting — answered, declined, or its turn ended. */
  onQuestionSettled: (callback) => subscribe('ask:settled', callback),

  // Listen for orchestrator progress. Agent runs are unattended, so these are the only
  // window into what a session is doing while it does it.
  onOrchestratorActivity: (callback) => subscribe('orchestrator:activity', callback),
  onOrchestratorContent: (callback) => subscribe('orchestrator:content', callback),
  onOrchestratorLog: (callback) => subscribe('orchestrator:log', callback),

  // Snitch items are edited by people in the UI and by agents in the workspace, so the panel
  // reloads on this rather than trusting whatever it last rendered.
  onSnitchChanged: observeSnitchRecords,

  // What the window looked like for a turn: how full it was, and what had to be folded away.
  onChatNotice: (callback: (notice: import('../api/toasts').ToastInput & { id: string; threadId: string }) => void) => subscribe('chat:notice', callback),
  onChatContext: (callback) => subscribe('chat:context', callback),
  onMemoryChanged: (callback: (change: { at: number }) => void) => subscribe('memory:changed', callback),

  // The queue moved: something was claimed, finished, or fell due.
  routingEnabled: (): Promise<boolean> => invoke('routing:enabled'),
  setRoutingEnabled: async (value: boolean): Promise<boolean> => invoke('routing:set', value, await agentAuthority()),
  listProfiles: () => invoke('orchestration:list'),
  selectProfile: (id: string | null) => invoke('orchestration:select', id),
  profilesLocation: () => invoke('orchestration:location'),
  renameProfile: (id: string, name: string) => invoke('orchestration:rename', id, name),
  setProfileMode: (id: string, mode: 'local' | 'distributed' | 'provider' | null) => invoke('orchestration:setMode', id, mode),
  saveProfile: (input: unknown) => invoke('orchestration:save', input),
  removeProfile: (id: string) => invoke('orchestration:remove', id),
  onAgentsChanged: (callback: (change: { at: number }) => void) => subscribe('agents:changed', callback),
  onAgentNotable: (callback) => subscribe('agents:notable', callback),
  onAgentActivate: (callback: (event: { taskId: string }) => void) => subscribe('agents:activate', callback),
  onAgentActivity: (callback) => subscribe('agents:activity', callback),
  onAgentContent: (callback: (chunk: { taskId: string; content: string; sessionId?: string; revision?: number; contentOffset?: number }) => void) =>
    subscribe('agents:content', callback),

  // Console output from a run or a debug session, and how it ended.
  onEnvironmentOutput: (callback: (chunk: { id?: string; data: string; source: 'run' | 'debug' }) => void) =>
    subscribe('env:output', callback),
  onEnvironmentExit: (callback: (exit: { id?: string; code: number; signal?: number; source: 'run' | 'debug' }) => void) =>
    subscribe('env:exit', callback),
  onDebugState: (callback) => subscribe('env:debug-state', callback),
  /** The workspace moved because a directory was opened in the environment. */
  onWorkspaceChanged: (callback: (change: { workspace: string; confirmed: boolean }) => void) =>
    subscribe('mcp:workspace-changed', callback),
  onRemoteChanged: (callback) => subscribe('remote:changed', callback),
  /** Fires when another box pairs with this one, or its listener changes state. */
  onNodeAgentChanged: observeNodeAgentStatus,
  onRemotePairingInvalidated: (callback: (event: { offerId: string }) => void) =>
    subscribe('remote:pairing-invalidated', callback),
  onConversationsChanged: observeConversationChanges,

  // The updater's state, whenever it changes.
  onUpdateState: subscribeDesktopUpdates,
  /** Main asks immediately before an automatic restart; App replies through restartPrepared. */
  onUpdateRestartRequested: (callback: (request: { requestId: string; version: string }) => void) =>
    subscribe('updates:prepare-restart', callback),
  /** Main abandoned that exact restart attempt, so the renderer may accept input again. */
  onUpdateRestartReleased: (callback: (release: { requestId: string }) => void) =>
    subscribe('updates:restart-released', callback),

  // Download progress and state changes from the Model Hub's queue.
  onHubDownloads: subscribeHubDownloads,
  // A source's model list changed outside the renderer — a download was registered on it.
  onProvidersChanged: subscribeProviderChanges,

  // Terminal output, and the shell going away.
  onTerminalData: (callback: (chunk: { id: string; data: string; offset?: number }) => void) => subscribe('terminal:data', callback),
  onTerminalCommand: (callback: (session: import('../main/terminal').SessionInfo) => void) => subscribe('terminal:command', callback),
  onTerminalExit: (callback: (exit: { id: string; code: number; signal?: number }) => void) =>
    subscribe('terminal:exit', callback),

  // The recovery shell changed: it is driven by these pushes so a page that loaded late still
  // catches up, and a page that watches keeps rendering without polling.
  onRecoveryState: (callback) => subscribe('recovery:state', callback),

  // Host-validated detached-panel bridge; every subscription returns its cleanup.
  detached: detachedWindows,
};
