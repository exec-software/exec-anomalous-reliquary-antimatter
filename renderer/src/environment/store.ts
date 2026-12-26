import { useEffect, useSyncExternalStore } from 'react';
import type { Breakpoint, ConversationOutputOpen, DebugState, FileEntry, RunState } from '../types';
import type { NilProjectDescription, NilProjectLanguage, NilProjectTarget } from '../../../src/api/nilProject';
import type { NyBuildResult, NyDiagnostic, NyStatus } from '../../../src/api/ny';
import type { NativeBuildRequest, NativeBuildResult, NativeLanguage, NativeSourceRequest, ProjectBoard, BoardCard, BoardEdge } from '../../../src/api/nativeProject';

/**
 * The environment's state: what is open, what is unsaved, and what is running.
 *
 * Outside React, like the plugin stores, because four separate regions read it — the tree, the
 * tabs, the toolbar and the floating assistant — and the assistant in particular is rendered in
 * a layer of its own so that it can sit over everything. There is no common ancestor to hang a
 * context on that would not also constrain where things can be drawn.
 */

export interface OpenFile {
  path: string;
  /** What is in the editor right now. */
  text: string;
  /** What was last read from or written to disk; the difference is the dirty flag. */
  saved: string;
  /** mtime at the last read or write, so a save can notice the file changed underneath. */
  modified: number;
  revision?: string;
  binary: boolean;
}

const NO_DEBUG: DebugState = {
  phase: 'stopped',
  reason: null,
  frames: [],
  variables: [],
  resolved: [],
  error: null,
};

export interface CodeWorkspaceContext {
  threadId: string | null;
  title: string;
  path: string | null;
  identity?: string;
  available: boolean;
  reason?: string;
  ready: boolean;
}
export interface CodeWorkspaceActions {
  chooseWorkspace(): Promise<string | null>;
  bindWorkspace(path: string): Promise<string | null>;
}

export interface EnvironmentState {
  root: string;
  rootIdentity: string;
  ready: boolean;
  boundThreadId: string | null;
  boundChatTitle: string;
  pendingWorkspace: CodeWorkspaceContext | null;
  workspaceUnavailable: string | null;
  workspaceSwitching: boolean;
  /** Directory path → its children. Loaded a level at a time as things are expanded. */
  tree: Record<string, FileEntry[]>;
  expanded: string[];
  files: OpenFile[];
  activePath: string | null;
  /** Where the editor should scroll and flash, when something else chose the line. */
  reveal: { path: string; line: number } | null;
  breakpoints: Breakpoint[];
  command: string;
  manualRun: boolean;
  run: RunState | null;
  nyBuilding: boolean;
  project: NilProjectDescription | null;
  projectLoading: boolean;
  projectCreating: boolean;
  projectError: string | null;
  target: NilProjectTarget;
  sdk: NyStatus | null;
  diagnostics: NyDiagnostic[];
  buildOutput: string;
  buildResult: NyBuildResult | null;
  nativeResult: NativeBuildResult | null;
  nativeAction: 'check' | 'build' | 'test' | 'run' | 'debug' | null;
  board: ProjectBoard | null;
  boardDirty: boolean;
  boardConflict: ProjectBoard | null;
  boardError: string;
  task: 'check' | 'build' | 'run' | 'debug' | null;
  debug: DebugState;
  /** Console output since the last run started, as raw terminal bytes. */
  outputEpoch: number;
  busy: boolean;
  mutating: boolean;
  error: string;
}

const EMPTY: EnvironmentState = {
  root: '',
  rootIdentity: '',
  ready: false,
  boundThreadId: null, boundChatTitle: '', pendingWorkspace: null, workspaceUnavailable: null, workspaceSwitching: false,
  tree: {},
  expanded: [],
  files: [],
  activePath: null,
  reveal: null,
  breakpoints: [],
  command: '',
  manualRun: false,
  run: null,
  nyBuilding: false,
  project: null, projectLoading: false, projectCreating: false, projectError: null, target: 'vm', sdk: null,
  diagnostics: [], buildOutput: '', buildResult: null, task: null,
  nativeResult: null, nativeAction: null, board: null, boardDirty: false, boardConflict: null, boardError: '',
  debug: NO_DEBUG,
  outputEpoch: 0,
  busy: false,
  mutating: false,
  error: '',
};

let state = EMPTY;
let wired = false;
let workspaceVersion = 0;
let entryVersion = 0;
let directoryRead = 0;
const directoryRequests = new Map<string, number>();
let openRequest = 0;
let runRequest = 0;
let nyBuildVersion = 0;
let projectRequest = 0;
let boardLoad: { opening: number; pending: Promise<void> } | null = null;
let boardSave: { opening: number; pending: Promise<boolean> } | null = null;
let boardConnection: number | null = null;
let workspaceContext: CodeWorkspaceContext | null = null;
let workspaceCallbacks: CodeWorkspaceActions | null = null;
let workspaceContextVersion = 0;
let workspaceContextKey = '';
let workspaceContextConfigured = false;
let fileChange: Promise<void> | null = null;
const pendingSaves = new Set<Promise<boolean>>();
const contextKey = (context: CodeWorkspaceContext) => JSON.stringify([context.threadId, context.path, context.identity, context.available, context.ready, context.reason]);
const changesWorkspace = (context: CodeWorkspaceContext) =>
  !context.available || context.path !== state.root || (!!context.identity && context.identity !== state.rootIdentity);
const hasWork = () => !!state.task || state.nyBuilding || !!(state.run && !state.run.exit) || state.debug.phase !== 'stopped';
export const environmentSnapshot = (): Readonly<EnvironmentState> => state;

export function canCreateNativeProject(current: Readonly<EnvironmentState>): boolean {
  return !!current.root && !current.busy && !current.workspaceUnavailable && !current.pendingWorkspace && !current.workspaceSwitching
    && !!current.sdk && (current.sdk.projectOnly !== true || current.sdk.nativeCreate === true);
}

export function canUseProjectBoard(current: Readonly<EnvironmentState>): boolean {
  return !!current.root && !!current.sdk && (current.sdk.projectOnly !== true || current.sdk.projectBoard === true);
}

export const PROJECT_BOARD_CARD_LIMIT = 500;

const projectTargets = new Map<string, NilProjectTarget>();
const commands = new Map<string, { command: string; manualRun: boolean }>();
const completedRuns = new Map<string, { code: number; signal?: number }>();
const listeners = new Set<() => void>();

const emit = () => listeners.forEach((listener) => listener());
const set = (patch: Partial<EnvironmentState>) => {
  state = { ...state, ...patch };
  emit();
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

function appendBoardCard(path: string, label: string): void {
  const board = state.board;
  if (!board || board.cards.length >= PROJECT_BOARD_CARD_LIMIT || board.cards.some((card) => card.path === path)) return;
  const position = board.cards.length;
  const card = { id: crypto.randomUUID(), path, label, x: 32 + (position % 3) * 250, y: Math.min(20000, 32 + Math.floor(position / 3) * 140) };
  set({ board: { ...board, cards: [...board.cards, card] }, boardDirty: true });
}

async function waitForWorkspaceSwitch(): Promise<void> {
  while (state.workspaceSwitching) await new Promise<void>(resolve => {
    const unsubscribe = subscribe(() => {
      if (!state.workspaceSwitching) { unsubscribe(); resolve(); }
    });
  });
}

/** Host binding events can reach React before the picker/bind IPC reply does. */
async function adoptChosenWorkspace(path: string, context: CodeWorkspaceContext | null, version: number): Promise<boolean> {
  const sameChoice = () => workspaceContext?.threadId === context?.threadId && workspaceContext?.path === path;
  const waitingForHost = workspaceContext?.threadId === context?.threadId && workspaceContext?.ready === false;
  if (version !== workspaceContextVersion && !sameChoice() && !waitingForHost) return false;
  if (workspaceContext && (version === workspaceContextVersion || waitingForHost)) {
    workspaceContext = { ...workspaceContext, path, identity: undefined, available: true, ready: true, reason: undefined };
    // Keep the last prop key until React delivers the host's changed binding. A sync store
    // render can otherwise replay the old props before its queued setState is committed.
    workspaceContextVersion++;
  }
  if (workspaceContext) {
    await actions.switchWorkspace('preserve');
    await waitForWorkspaceSwitch();
    return sameChoice() && state.root === path && !state.pendingWorkspace;
  }
  return actions.open(path);
}

const api = () => window.electronAPI.environment;

const readable = (error: unknown): string =>
  (error as Error).message.replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, '');

export const active = (): OpenFile | null =>
  state.files.find((file) => file.path === state.activePath) ?? null;

export function nilFileKind(file: OpenFile | null): 'source' | 'artifact' | null {
  if (!file) return null;
  if (/\.nil$/i.test(file.path)) return 'artifact';
  return !file.binary && /\.(ny|matrix|mat)$/i.test(file.path) ? 'source' : null;
}

export const analysisDocuments = (): { path: string; text: string }[] => state.files
  .filter(file => !file.binary && file.text !== file.saved && /\.(ny|matrix|mat)$/i.test(file.path))
  .map(({ path, text }) => ({ path, text }));

export const nativeAnalysisDocuments = (): { path: string; text: string }[] => state.files
  .filter(file => !file.binary && /\.(rs|c|cc|cpp|cxx|h|hh|hpp|hxx)$/i.test(file.path)).map(({ path, text }) => ({ path, text }));

export const isDirty = (file: OpenFile): boolean => file.text !== file.saved;

/** Paths whose editor buffers have not been written. Automatic restart treats these as blockers. */
export const dirtyFilePaths = (): string[] => [...state.files.filter(isDirty).map((file) => file.path), ...(state.boardDirty ? ['.antimatter/project-board.json'] : [])];

/** Breakpoints for one file, which is what the editor gutter draws. */
export const breakpointsIn = (path: string): number[] =>
  state.breakpoints.filter((breakpoint) => breakpoint.file === path).map((breakpoint) => breakpoint.line);

/** Where execution is stopped, when it is stopped in the file on screen. */
export const pausedAt = (path: string): number | null => {
  if (state.debug.phase !== 'paused') return null;
  const frame = state.debug.frames.find((entry) => entry.id === state.debug.selectedFrameId) ?? state.debug.frames[0];
  return frame && frame.file === path ? frame.line : null;
};

const BREAKPOINTS_KEY = 'antimatter.environment.breakpoints';

/** Breakpoints outlive a session — losing them on every restart makes them not worth setting. */
function loadBreakpoints(root: string): Breakpoint[] {
  try {
    const stored = JSON.parse(localStorage.getItem(BREAKPOINTS_KEY) ?? '{}') as Record<string, Breakpoint[]>;
    return stored[root] ?? [];
  } catch {
    return [];
  }
}

function saveBreakpoints(root: string, breakpoints: Breakpoint[]): void {
  try {
    const stored = JSON.parse(localStorage.getItem(BREAKPOINTS_KEY) ?? '{}') as Record<string, Breakpoint[]>;
    localStorage.setItem(BREAKPOINTS_KEY, JSON.stringify({ ...stored, [root]: breakpoints }));
  } catch {
    // A browser that refuses storage is not a reason to refuse a breakpoint.
  }
}

const parentPath = (path: string) => path.slice(0, Math.max(0, path.lastIndexOf('/')));
export const isWithinEntry = (path: string, entry: string): boolean => path === entry || path.startsWith(entry + '/');

async function reloadChangedParents(...paths: string[]): Promise<void> {
  const directories = new Set<string>();
  for (const path of paths) {
    let directory = parentPath(path);
    while (directory && !Object.hasOwn(state.tree, directory)) directory = parentPath(directory);
    directories.add(directory);
  }
  for (const directory of state.expanded) {
    if (!Object.hasOwn(state.tree, directory)) directories.add(directory);
  }
  await Promise.all([...directories].map((directory) => actions.reload(directory)));
}

function retargetOpenEntries(source: string, destination: string | null): void {
  const contains = (path: string) => isWithinEntry(path, source);
  const retarget = (path: string) => destination !== null && contains(path) ? destination + path.slice(source.length) : path;
  const keep = (path: string) => destination !== null || !contains(path);
  const isStale = (path: string) => destination !== null && !contains(path) && isWithinEntry(path, destination);
  const keepCached = (path: string) => keep(path) && !isStale(path);
  const files = state.files.filter((file) => keep(file.path)).map((file) => ({ ...file, path: retarget(file.path) }));
  const activePath = state.activePath && keep(state.activePath) ? retarget(state.activePath) : files.at(-1)?.path ?? null;
  const breakpoints = state.breakpoints.filter((point) => keepCached(point.file)).map((point) => ({ ...point, file: retarget(point.file) }));
  const tree = Object.fromEntries(Object.entries(state.tree).filter(([path]) => keepCached(path)).map(([path, entries]) => [
    retarget(path),
    entries.filter((entry) => entry.path !== source && keepCached(entry.path)).map((entry) => ({ ...entry, path: retarget(entry.path) })),
  ]));
  const prefix = state.root + ':';
  for (const key of commands.keys()) {
    if (key.startsWith(prefix) && isStale(key.slice(prefix.length))) commands.delete(key);
  }
  for (const [key, command] of [...commands]) {
    if (!key.startsWith(prefix) || !contains(key.slice(prefix.length))) continue;
    commands.delete(key);
    if (destination !== null) commands.set(prefix + retarget(key.slice(prefix.length)), command);
  }
  if (state.breakpoints.some((point) => contains(point.file) || isStale(point.file))) saveBreakpoints(state.root, breakpoints);
  const savedCommand = activePath === null ? undefined : commands.get(prefix + activePath);
  set({
    files, activePath, breakpoints, tree,
    expanded: state.expanded.filter(keepCached).map(retarget),
    reveal: state.reveal && keepCached(state.reveal.path) ? { ...state.reveal, path: retarget(state.reveal.path) } : null,
    diagnostics: state.diagnostics.filter((item) => !item.path || keepCached(item.path))
      .map((item) => item.path ? { ...item, path: retarget(item.path) } : item),
    command: savedCommand?.command ?? '',
    manualRun: savedCommand?.manualRun ?? false,
  });
}

async function changeWorkspaceFiles(change: (version: number) => Promise<void>): Promise<void> {
  if (!state.root || state.busy || state.projectCreating || state.workspaceSwitching || fileChange) return;
  const version = workspaceVersion;
  const operation = Promise.resolve().then(async () => {
    await Promise.all(pendingSaves);
    if (version !== workspaceVersion) return;
    await change(version);
  }).catch((error) => {
    if (version === workspaceVersion) set({ error: readable(error) });
  }).finally(() => {
    fileChange = null;
    set({ mutating: false });
  });
  fileChange = operation;
  set({ mutating: true, error: '' });
  await operation;
}

export const actions = {
  /** Follow the active chat without discarding buffers or stopping tasks implicitly. */
  async followWorkspace(context: CodeWorkspaceContext, callbacks: CodeWorkspaceActions): Promise<void> {
    workspaceContextConfigured = true;
    workspaceCallbacks = callbacks;
    const key = contextKey(context);
    if (key === workspaceContextKey) {
      if (state.boundThreadId === context.threadId && state.boundChatTitle !== context.title) set({ boundChatTitle: context.title });
      return;
    }
    workspaceContext = context;
    workspaceContextKey = key;
    const version = ++workspaceContextVersion;
    if (!context.ready) { set({ pendingWorkspace: context }); return; }
    const changesRoot = changesWorkspace(context);
    if (state.root && changesRoot && (dirtyFilePaths().length || hasWork())) {
      set({ pendingWorkspace: context }); return;
    }
    await actions.switchWorkspace('preserve', version);
  },

  async switchWorkspace(choice: 'save' | 'discard' | 'preserve', expectedVersion = workspaceContextVersion): Promise<boolean> {
    if (fileChange) await fileChange;
    const context = workspaceContext;
    if (!context?.ready || expectedVersion !== workspaceContextVersion || state.workspaceSwitching) return false;
    set({ workspaceSwitching: true, error: '' });
    try {
      const changesRoot = changesWorkspace(context);
      if (choice === 'save' && !await actions.saveAll()) return false;
      if (expectedVersion !== workspaceContextVersion) return false;
      if (choice === 'preserve' && state.root && changesRoot && (dirtyFilePaths().length || hasWork())) {
        set({ pendingWorkspace: context }); return false;
      }
      if (hasWork() && changesRoot) await actions.stop();
      if (expectedVersion !== workspaceContextVersion) return false;
      if (!context.available) {
        openRequest++; workspaceVersion++; runRequest++; nyBuildVersion++; projectRequest++;
        set({ ...EMPTY, ready: true, boundThreadId: context.threadId, boundChatTitle: context.title,
          workspaceUnavailable: context.reason || 'This chat’s folder is unavailable. Choose a folder to continue.',
          outputEpoch: state.outputEpoch + 1, workspaceSwitching: true, projectCreating: state.projectCreating, sdk: state.sdk });
        return true;
      }
      const opened = await actions.open(context.path, context.threadId ?? undefined, context.title);
      if (opened && expectedVersion === workspaceContextVersion) set({ pendingWorkspace: null, workspaceUnavailable: null });
      return opened;
    } finally {
      set({ workspaceSwitching: false });
      // A newer chat may have arrived while an older open/save was awaiting IPC.
      if (expectedVersion !== workspaceContextVersion && workspaceContext?.ready) {
        const latest = workspaceContext;
        if (state.root && changesWorkspace(latest) && (dirtyFilePaths().length || hasWork())) set({ pendingWorkspace: latest });
        else void actions.switchWorkspace('preserve');
      }
    }
  },

  async chooseFolder(): Promise<void> {
    if (state.busy || state.mutating || state.projectCreating || state.workspaceSwitching || state.pendingWorkspace || hasWork()) return;
    const version = workspaceContextVersion;
    const context = workspaceContext; const callbacks = workspaceCallbacks;
    if (!await actions.saveAll() || version !== workspaceContextVersion) return;
    try {
      const chosen = callbacks ? await callbacks.chooseWorkspace() : await api().chooseFolder();
      if (chosen) await adoptChosenWorkspace(chosen, context, version);
    } catch (error) { if (version === workspaceContextVersion) set({ error: readable(error) }); }
  },

  /** Open a host-selected folder; chat IDs bind the host's file service to the same identity. */
  async open(directory: string | null, threadId?: string, chatTitle = ''): Promise<boolean> {
    if (fileChange) await fileChange;
    const opening = ++openRequest;
    const previousRoot = state.root;
    const previousIdentity = state.rootIdentity;
    // Invalidate outstanding root-relative reads/saves before the host begins switching.
    if (directory !== previousRoot) { workspaceVersion++; runRequest++; nyBuildVersion++; }
    projectRequest++;
    set({ busy: true, error: '' });
    try {
      const { root, identity, entries } = await api().open(directory, threadId);
      if (opening !== openRequest) return false;
      const changed = root !== previousRoot || identity !== previousIdentity;
      if (root === previousRoot && identity !== previousIdentity) { workspaceVersion++; runRequest++; nyBuildVersion++; }
      set({
        ...(changed ? { project: null, projectError: null, diagnostics: [], buildOutput: '', buildResult: null, task: null, debug: NO_DEBUG,
          nativeResult: null, nativeAction: null, board: null, boardDirty: false, boardConflict: null, boardError: '',
          command: '', manualRun: false, reveal: null, outputEpoch: state.outputEpoch + 1 } : {}),
        root, rootIdentity: identity, ready: true, boundThreadId: threadId ?? null, boundChatTitle: chatTitle,
        workspaceUnavailable: null, tree: { '': entries }, expanded: [],
        files: changed ? [] : state.files,
        activePath: changed ? null : state.activePath,
        breakpoints: loadBreakpoints(root), run: changed ? null : state.run,
        nyBuilding: changed ? false : state.nyBuilding,
      });
      await actions.refreshProject();
      return opening === openRequest;
    } catch (error) {
      if (opening === openRequest) set({ error: readable(error) });
      return false;
    } finally {
      if (opening === openRequest) set({ busy: false });
    }
  },

  async reload(directory = ''): Promise<void> {
    if (!state.root || state.busy) return;
    const version = workspaceVersion;
    const snapshot = entryVersion;
    const request = ++directoryRead;
    directoryRequests.set(directory, request);
    const current = () => version === workspaceVersion && snapshot === entryVersion && directoryRequests.get(directory) === request;
    try {
      const entries = await api().list(directory);
      if (!current()) return;
      set({ tree: { ...state.tree, [directory]: entries } });
    } catch (error) {
      if (current()) set({ error: readable(error) });
    } finally {
      if (directoryRequests.get(directory) === request) directoryRequests.delete(directory);
    }
  },

  async toggleDirectory(path: string): Promise<void> {
    if (state.expanded.includes(path)) {
      set({ expanded: state.expanded.filter((entry) => entry !== path) });
      return;
    }
    set({ expanded: [...state.expanded, path] });
    if (!Object.hasOwn(state.tree, path)) await actions.reload(path);
  },

  async openFile(path: string): Promise<void> {
    if (!state.root || state.busy) return;
    const version = workspaceVersion;
    const snapshot = entryVersion;
    const already = state.files.find((file) => file.path === path);
    if (already && !/\.nil$/i.test(path)) {
      if (state.activePath !== path) set({ activePath: path, command: '', manualRun: false });
      void actions.suggestCommand(path);
      void actions.refreshProject();
      return;
    }

    try {
      const content = await api().read(path);
      if (version !== workspaceVersion || snapshot !== entryVersion) return;
      if (!/\.nil$/i.test(content.path) && state.files.some((file) => file.path === content.path)) {
        actions.select(content.path);
        return;
      }
      const file: OpenFile = {
        path: content.path,
        text: content.text,
        saved: content.text,
        modified: content.modified,
        revision: content.revision,
        binary: content.binary,
      };
      set({ files: [...state.files.filter(entry => entry.path !== file.path), file], activePath: file.path,
        ...(state.activePath !== file.path ? { command: '', manualRun: false } : {}), error: '' });
      void actions.suggestCommand(file.path);
      void actions.refreshProject();
    } catch (error) {
      if (version === workspaceVersion && snapshot === entryVersion) set({ error: readable(error) });
    }
  },

  edit(path: string, text: string): void {
    set({ files: state.files.map((file) => (file.path === path ? { ...file, text } : file)),
      diagnostics: state.diagnostics.filter(item => item.path !== path) });
  },

  select(path: string): void {
    set({ activePath: path, reveal: null, ...(state.activePath !== path ? { command: '', manualRun: false } : {}) });
    void actions.suggestCommand(path);
    void actions.refreshProject();
  },

  /** Opens a file at a line — how the call stack and the assistant point at code. */
  async reveal(path: string, line: number): Promise<void> {
    const version = workspaceVersion;
    await actions.openFile(path);
    if (version === workspaceVersion && state.files.some(file => file.path === path)) set({ activePath: path, reveal: { path, line } });
  },

  async revealReportedOutput(output: Extract<ConversationOutputOpen, { kind: 'editor' }>, threadId: string, title: string): Promise<void> {
    const changed = () => new Error('The reported output or its folder changed. Open it from its current workspace in Code.');
    const sameRoot = state.root === output.workspace && state.rootIdentity === output.identity;
    if (state.root && !sameRoot && (dirtyFilePaths().length || hasWork())) {
      throw new Error('Finish the current Code work before opening this conversation output.');
    }
    if (!await actions.open(output.workspace, threadId, title) || state.root !== output.workspace ||
      state.rootIdentity !== output.identity || state.boundThreadId !== threadId) throw changed();
    const version = workspaceVersion;
    const entries = entryVersion;
    const content = await api().read(output.path);
    if (version !== workspaceVersion || entries !== entryVersion || state.rootIdentity !== output.identity ||
      state.boundThreadId !== threadId || content.path !== output.path || content.binary || content.revision !== output.revision) {
      throw changed();
    }
    const existing = state.files.find((file) => file.path === output.path);
    const dirty = existing && existing.text !== existing.saved;
    if (dirty && existing.revision !== output.revision) throw new Error('Keep or discard your unsaved changes in Code first.');
    const file: OpenFile = dirty ? existing : {
      path: content.path, text: content.text, saved: content.text, modified: content.modified, revision: content.revision, binary: false,
    };
    set({ files: [...state.files.filter((item) => item.path !== file.path), file], activePath: file.path,
      reveal: { path: file.path, line: 1 }, ...(state.activePath !== file.path ? { command: '', manualRun: false } : {}), error: '' });
    void actions.suggestCommand(file.path);
    void actions.refreshProject();
  },

  clearReveal(): void {
    if (state.reveal) set({ reveal: null });
  },

  close(path: string): void {
    const remaining = state.files.filter((file) => file.path !== path);
    const selecting = state.activePath === path;
    const next = selecting ? remaining.at(-1)?.path ?? null : state.activePath;
    set({
      files: remaining,
      activePath: next,
      ...(selecting ? { command: '', manualRun: false } : {}),
      diagnostics: state.diagnostics.filter(item => item.path !== path),
    });
    if (selecting && next !== null) void actions.suggestCommand(next);
    void actions.refreshProject();
  },

  save(path?: string): Promise<boolean> {
    const file = path ? state.files.find((entry) => entry.path === path) : active();
    if (!file || file.binary || state.busy || state.mutating) return Promise.resolve(false);
    const root = state.root; const version = workspaceVersion;
    const saving: Promise<boolean> = (async () => {
      if (!await api().unchanged(file.path, file.modified)) throw new Error(`${file.path} changed on disk. Reopen it or reconcile the changes before saving.`);
      if (root !== state.root || version !== workspaceVersion || state.busy) return false;
      const written = await api().write(file.path, file.text, file.revision ? { root, revision: file.revision } : undefined);
      if (root !== state.root || version !== workspaceVersion || state.busy) return false;
      set({
        files: state.files.map((entry) =>
          entry.path === file.path ? { ...entry, saved: written.text, modified: written.modified, revision: written.revision } : entry
        ),
        error: '',
      });
      if (/(^|\/)nil\.project\.(nildata|json|ya?ml)$/i.test(file.path)) await actions.refreshProject();
      return true;
    })().catch((error) => {
      if (root === state.root && version === workspaceVersion) set({ error: readable(error) });
      return false;
    }).finally(() => pendingSaves.delete(saving));
    pendingSaves.add(saving);
    return saving;
  },

  async saveAndClose(path: string): Promise<boolean> {
    const version = workspaceVersion;
    const thread = state.boundThreadId;
    if (!await actions.save(path) || version !== workspaceVersion || thread !== state.boundThreadId) return false;
    const file = state.files.find((entry) => entry.path === path);
    if (file && isDirty(file)) return false;
    actions.close(path);
    return true;
  },

  create(path: string, kind: 'file' | 'directory'): Promise<void> {
    return changeWorkspaceFiles(async (version) => {
      const entry = await api().create(path, kind);
      if (version !== workspaceVersion) return;
      entryVersion++;
      await reloadChangedParents(entry.path);
      if (version === workspaceVersion && kind === 'file') await actions.openFile(entry.path);
    });
  },

  rename(from: string, to: string): Promise<void> {
    return changeWorkspaceFiles(async (version) => {
      const prefix = state.root === '/' ? '/' : state.root + '/';
      const destination = to.startsWith(prefix) ? to.slice(prefix.length) : to;
      const conflicting = state.files.find((file) => !isWithinEntry(file.path, from) &&
        (isWithinEntry(file.path, destination) || isWithinEntry(destination, file.path)));
      if (conflicting) throw new Error(`Close ${conflicting.path} before moving an entry there.`);
      const entry = await api().rename(from, to);
      if (version !== workspaceVersion) return;
      entryVersion++;
      retargetOpenEntries(from, entry.path);
      await reloadChangedParents(from, entry.path);
      if (version === workspaceVersion) void actions.refreshProject();
    });
  },

  remove(path: string): Promise<void> {
    return changeWorkspaceFiles(async (version) => {
      try {
        await api().remove(path);
      } catch (error) {
        // A failed recursive removal can leave part of the tree in place.
        // Reload its parent and keep open buffers available for recovery.
        entryVersion++;
        set({
          tree: Object.fromEntries(Object.entries(state.tree).filter(([directory]) => !isWithinEntry(directory, path))),
          expanded: state.expanded.filter((directory) => !isWithinEntry(directory, path)),
        });
        await reloadChangedParents(path);
        throw error;
      }
      if (version !== workspaceVersion) return;
      entryVersion++;
      retargetOpenEntries(path, null);
      await reloadChangedParents(path);
      if (version === workspaceVersion) void actions.refreshProject();
    });
  },

  setCommand(command: string): void {
    if (state.activePath) commands.set(`${state.root}:${state.activePath}`, { command, manualRun: state.manualRun });
    set({ command });
  },

  setManualRun(manualRun: boolean): void {
    if (hasWork()) return;
    set({ manualRun });
    actions.setCommand(manualRun || !state.activePath ? '' : `ny run ${JSON.stringify(state.activePath)}`);
  },

  async suggestCommand(path: string): Promise<void> {
    const { root, command: before, manualRun } = state;
    try {
      const existing = commands.get(`${root}:${path}`);
      const command = existing?.command ?? await api().suggestCommand(path);
      if (state.root === root && state.activePath === path && state.command === before && state.manualRun === manualRun) {
        set({ command, manualRun: existing?.manualRun ?? manualRun });
      }
    } catch {
      // A guess that fails is not worth reporting; the field is editable.
    }
  },

  /** Saves the open file first: running the previous version is a special kind of maddening. */
  async saveAll(): Promise<boolean> {
    if (state.mutating) return false;
    const version = workspaceVersion;
    if (state.boardDirty && !await actions.saveBoard()) return false;
    for (const file of state.files.filter(isDirty)) {
      if (version !== workspaceVersion || state.busy || !await actions.save(file.path)) return false;
    }
    if (version !== workspaceVersion || state.busy) return false;
    if (state.files.some(isDirty)) { set({ error: 'Source changed while saving. Save again before starting the task.' }); return false; }
    return true;
  },

  async reloadFile(path: string): Promise<void> {
    const version = workspaceVersion;
    const current = state.files.find((file) => file.path === path);
    if (current && isDirty(current)) throw new Error('Save this file before reloading changes from the board.');
    const content = await api().read(path);
    if (version !== workspaceVersion) return;
    const latest = state.files.find((file) => file.path === path);
    if (latest && isDirty(latest)) throw new Error('The editor changed while reloading. Reconcile the source before continuing.');
    set({ files: state.files.map((file) => file.path === path ? { ...content, saved: content.text } : file) });
  },

  loadBoard(): Promise<void> {
    if (!canUseProjectBoard(state) || state.busy || state.workspaceSwitching || state.pendingWorkspace || state.board) return Promise.resolve();
    const opening = openRequest;
    if (boardLoad?.opening === opening) return boardLoad.pending;
    const pending = Promise.resolve().then(async () => {
      if (opening !== openRequest) return;
      set({ boardError: '' });
      const board = await window.electronAPI.nativeProject.board();
      if (opening === openRequest && !state.board && board.root === state.root) set({ board, boardDirty: false, boardConflict: null });
    }).catch((error) => {
      if (opening === openRequest) set({ boardError: readable(error) });
    }).finally(() => {
      if (boardLoad?.pending === pending) boardLoad = null;
    });
    boardLoad = { opening, pending };
    return pending;
  },

  async createBoardSource(input: NativeSourceRequest): Promise<boolean> {
    if (!canUseProjectBoard(state) || !state.board || state.board.cards.length >= PROJECT_BOARD_CARD_LIMIT
      || input.root !== state.root || state.pendingWorkspace || boardConnection === openRequest) return false;
    const opening = openRequest;
    let completed = false;
    await changeWorkspaceFiles(async () => {
      if (opening !== openRequest || state.pendingWorkspace) return;
      const created = await window.electronAPI.nativeProject.createSource(input);
      if (opening !== openRequest) return;
      entryVersion++;
      appendBoardCard(created.path, input.name);
      await reloadChangedParents(created.path);
      if (opening === openRequest && !state.pendingWorkspace) await actions.openFile(created.path);
      completed = opening === openRequest;
    });
    return completed;
  },

  editBoard(cards: BoardCard[], edges: BoardEdge[]): void {
    if (!state.board || state.mutating || state.workspaceSwitching || state.pendingWorkspace || boardConnection === openRequest) return;
    set({ board: { ...state.board, cards, edges }, boardDirty: true });
  },

  addBoardFile(path: string): void {
    if (!canUseProjectBoard(state) || state.busy || state.mutating || state.workspaceSwitching
      || state.pendingWorkspace || boardConnection === openRequest) return;
    appendBoardCard(path, path.split('/').pop() || path);
  },

  saveBoard(): Promise<boolean> {
    const opening = openRequest;
    if (boardSave?.opening === opening) return boardSave.pending;
    if (!state.boardDirty || !state.board) return Promise.resolve(true);
    if (state.busy) return Promise.resolve(false);
    if (state.boardConflict) {
      set({ error: 'Resolve the project board conflict before saving.' });
      return Promise.resolve(false);
    }
    const pending = Promise.resolve().then(async () => {
      try {
        while (opening === openRequest && state.boardDirty && state.board) {
          const current = state.board;
          const result = await window.electronAPI.nativeProject.saveBoard({ root: current.root, expectedRevision: current.revision, cards: current.cards, edges: current.edges });
          if (opening !== openRequest || result.board.root !== state.root) return false;
          if (!result.saved) { set({ boardConflict: result.board, error: 'The project board changed in another window. Choose which version to keep.' }); return false; }
          if (state.board === current) set({ board: result.board, boardDirty: false, error: '' });
          else set({ board: state.board ? { ...state.board, revision: result.board.revision } : result.board });
        }
        return opening === openRequest;
      } catch (error) { if (opening === openRequest) set({ error: readable(error) }); return false; }
      finally { if (boardSave?.pending === pending) boardSave = null; }
    });
    boardSave = { opening, pending };
    return pending;
  },

  resolveBoardConflict(keepDraft: boolean): void {
    if (!state.boardConflict || !state.board || state.busy || state.mutating || state.workspaceSwitching) return;
    set({ board: keepDraft ? { ...state.board, revision: state.boardConflict.revision } : state.boardConflict,
      boardDirty: keepDraft, boardConflict: null, error: '' });
    if (keepDraft) void actions.saveBoard();
  },

  async connectBoardCards(edge: BoardEdge): Promise<void> {
    const opening = openRequest;
    if (!canUseProjectBoard(state) || !state.board || state.busy || state.mutating || state.workspaceSwitching
      || state.pendingWorkspace || state.boardConflict || boardConnection === opening) return;
    boardConnection = opening;
    try {
      if (!await actions.saveAll() || opening !== openRequest || state.pendingWorkspace) return;
      const board = state.board;
      const source = board?.cards.find((card) => card.id === edge.from);
      if (!board || !source) return;
      await changeWorkspaceFiles(async () => {
        if (opening !== openRequest || state.pendingWorkspace) return;
        const content = await api().read(source.path);
        if (opening !== openRequest || state.pendingWorkspace) return;
        if (state.files.some(isDirty) || content.binary || !content.revision) throw new Error('Save or reopen the source before connecting cards.');
        const result = await window.electronAPI.nativeProject.connectCards({ root: board.root, expectedRevision: board.revision, cards: board.cards, edges: board.edges, edge, sourceRevision: content.revision });
        if (opening !== openRequest || result.board.root !== state.root) return;
        const sourceApplied = result.saved || (result.sourceApplied ?? state.sdk?.projectOnly !== true);
        if (result.saved) {
          set({ board: result.board, boardDirty: false, error: '' });
        } else {
          const edges = sourceApplied ? [...board.edges.filter((item) => item.from !== edge.from || item.to !== edge.to), edge] : board.edges;
          set({ board: { ...board, edges }, boardConflict: result.board, boardDirty: true,
            error: sourceApplied ? 'The source declaration was kept. Resolve the board conflict.' : 'Resolve the board conflict before connecting these cards again.' });
        }
        if (sourceApplied) await actions.reloadFile(source.path);
      });
    } finally {
      if (boardConnection === opening) boardConnection = null;
    }
  },

  async createNativeProject(name: string, language: NativeLanguage): Promise<boolean> {
    if (!canCreateNativeProject(state) || state.mutating || state.projectCreating || hasWork()) return false;
    const { root, sdk } = state;
    const version = workspaceVersion, opening = openRequest;
    const contextVersion = workspaceContextVersion, context = workspaceContext, callbacks = workspaceCallbacks;
    const current = () => version === workspaceVersion && opening === openRequest && contextVersion === workspaceContextVersion;
    set({ projectCreating: true, error: '' });
    try {
      await Promise.all(pendingSaves);
      if (!current() || !await actions.saveAll() || !current()) return false;
      const created = await window.electronAPI.nativeProject.create({ root, directory: name, name, language });
      if (!current() || !await actions.saveAll() || !current()) return false;
      if (context?.threadId && callbacks) {
        const bound = await callbacks.bindWorkspace(created.root);
        if (bound !== created.root || !await adoptChosenWorkspace(bound, context, contextVersion)) return false;
      } else if (!await actions.open(created.root)) return false;
      const inProject = () => state.root === created.root && state.boundThreadId === (context?.threadId ?? null);
      if (!inProject()) return false;
      await actions.openFile(created.entry);
      if (!inProject() || state.activePath !== created.entry) return false;
      if (!sdk?.projectOnly) {
        await actions.loadBoard();
        if (inProject() && state.board) {
          actions.editBoard([{ id: 'entry', path: created.entry, label: name, x: 40, y: 40 }], []);
          await actions.saveBoard();
        }
      }
      return inProject();
    } catch (error) {
      if (current()) set({ error: readable(error) });
      return false;
    } finally {
      set({ projectCreating: false });
    }
  },

  async nativeTask(kind: 'check' | 'build' | 'test' | 'run' | 'debug', input: NativeBuildRequest): Promise<void> {
    if (input.root !== state.root || state.pendingWorkspace || state.workspaceSwitching || state.workspaceUnavailable
      || state.busy || state.mutating || state.projectCreating || hasWork()) return;
    if (state.sdk?.projectOnly && (!state.sdk.nativeProjects || (kind === 'debug' && !state.sdk.nativeDebug))) return;
    const version = workspaceVersion, request = ++runRequest;
    const current = () => version === workspaceVersion && request === runRequest;
    set({ task: kind === 'test' ? 'check' : kind, error: '', nativeResult: null, nativeAction: kind,
      buildOutput: '', buildResult: null, diagnostics: [], outputEpoch: state.outputEpoch + 1,
      ...(kind === 'run' || kind === 'debug' ? { run: null } : {}) });
    try {
      if (!await actions.saveAll() || !current()) return;
      if (kind === 'debug') {
        const debug = await window.electronAPI.nativeProject.debug(input, state.breakpoints);
        if (current()) set({ debug });
      } else {
        const result = kind === 'run' ? await window.electronAPI.nativeProject.run(input) : await window.electronAPI.nativeProject.build({ ...input, action: kind });
        if (!current()) return;
        const build = 'build' in result ? result.build : result;
        const run = 'build' in result ? result.run : undefined;
        set({ nativeResult: build, diagnostics: build.diagnostics, buildOutput: build.output,
          ...(run ? { run: { ...run, exit: completedRuns.get(run.id) ?? run.exit } } : {}) });
      }
    } catch (error) { if (current()) set({ error: readable(error) }); }
    finally { if (current()) set({ task: null }); }
  },

  async refreshProject(): Promise<void> {
    const request = ++projectRequest; const root = state.root;
    set({ projectLoading: !!root });
    const [project, sdk] = await Promise.allSettled([
      root ? window.electronAPI.nilProject.describe(state.activePath ?? undefined) : Promise.resolve(null),
      window.electronAPI.ny.status(),
    ]);
    if (request !== projectRequest || root !== state.root) return;
    const description = project.status === 'fulfilled' ? project.value : null;
    const sdkStatus = sdk.status === 'fulfilled' ? sdk.value : null;
    set({ project: description, projectLoading: false,
      projectError: project.status === 'rejected' && project.reason?.status !== 501 ? readable(project.reason) : null,
      sdk: sdkStatus,
      target: description && (!sdkStatus?.projectOnly || description.guardedNative) ? projectTargets.get(description.projectFile) ?? 'vm' : 'vm',
    });
  },

  setTarget(target: NilProjectTarget): void {
    if (state.task || state.nyBuilding || state.debug.phase !== 'stopped' || (state.run && !state.run.exit)) return;
    if (target === 'native' && state.sdk?.projectOnly && !state.project?.guardedNative) return;
    if (state.project) projectTargets.set(state.project.projectFile, target);
    set({ target });
  },

  async createProject(name: string, language: NilProjectLanguage): Promise<boolean> {
    if (state.pendingWorkspace || state.workspaceSwitching || state.busy || state.mutating
        || state.projectCreating || state.sdk?.canCreate === false || hasWork()) return false;
    const contextVersion = workspaceContextVersion;
    const context = workspaceContext; const callbacks = workspaceCallbacks;
    set({ projectCreating: true, error: '' });
    try {
      if (!await actions.saveAll() || contextVersion !== workspaceContextVersion) return false;
      const created = await window.electronAPI.nilProject.create(name, language);
      if (!created || contextVersion !== workspaceContextVersion) return false;
      // Keep any edits made while the chooser was open before replacing the current buffers.
      if (!await actions.saveAll() || contextVersion !== workspaceContextVersion) return false;
      if (context?.threadId && callbacks) {
        const bound = await callbacks.bindWorkspace(created.root);
        if (bound !== created.root) return false;
        await adoptChosenWorkspace(bound, context, contextVersion);
        await waitForWorkspaceSwitch();
        if (workspaceContext?.threadId !== context.threadId) return false;
        // A chat binding can be published before both of its renderer updates arrive.
        if (state.root !== bound || state.boundThreadId !== context.threadId) await actions.open(bound, context.threadId, context.title);
        await waitForWorkspaceSwitch();
        if (workspaceContext?.threadId !== context.threadId || state.boundThreadId !== context.threadId) return false;
      } else await actions.open(created.root);
      if (state.root !== created.root) return false;
      await actions.openFile(created.entry);
      await actions.refreshProject();
      return state.root === created.root;
    } catch (error) {
      if (workspaceContext?.threadId === context?.threadId) set({ error: readable(error) });
      return false;
    } finally {
      set({ projectCreating: false });
    }
  },

  async check(): Promise<void> { await buildTask('check'); },
  async build(): Promise<void> { await buildTask('build'); },

  async run(): Promise<void> {
    if (state.pendingWorkspace || state.workspaceSwitching || state.workspaceUnavailable || state.busy || state.projectCreating || state.projectLoading || hasWork()) return;
    const request = ++runRequest; const version = workspaceVersion; const root = state.root;
    const file = active(); const { command, project, projectError, sdk, target } = state;
    const kind = nilFileKind(file);
    const manual = sdk?.projectOnly && sdk.canRunCommand && !project && (!kind || state.manualRun);
    const directArtifact = sdk?.projectOnly && !manual && kind === 'artifact';
    const current = () => version === workspaceVersion && request === runRequest && root === state.root;
    set({ task: 'run', nyBuilding: true });
    try {
      if (!await actions.saveAll() || !current()) return;
      if (projectError && !directArtifact) throw new Error(projectError);
      let nilPath = project?.projectFile;
      let runTarget = target;
      if (sdk?.projectOnly && !manual) {
        if (directArtifact && file) {
          if (!sdk.artifactRun) throw new Error('A compatible NIL interpreter is required to run this artifact.');
          nilPath = file.path;
          runTarget = 'vm';
        } else if (!project && kind === 'source' && file) {
          if (!sdk.standaloneRun) throw new Error('Set NIL_SDK_PATH to a compatible NIL SDK to run source files.');
          nilPath = file.path;
          runTarget = 'vm';
        } else if (!project || (target === 'native' ? !project.guardedNative : !sdk.canRun)) {
          throw new Error('Open a NIL project and configure a compatible NIL SDK for the selected target.');
        }
      }
      if (!nilPath && !command.trim()) throw new Error('There is no command to run. Type one in the toolbar.');
      set({ outputEpoch: state.outputEpoch + 1, error: '', run: null, nativeResult: null, nativeAction: null });
      const run = nilPath ? await window.electronAPI.nilProject.run(nilPath, runTarget)
        : !manual && file && kind && command === `ny run ${JSON.stringify(file.path)}` ? await window.electronAPI.ny.run(file.path)
          : await api().run(command, file?.path ?? command);
      if (current()) set({ run: { ...run, exit: completedRuns.get(run.id) ?? run.exit } });
    } catch (error) { if (current()) set({ error: readable(error) }); }
    finally { if (current()) set({ task: null, nyBuilding: false }); }
  },

  async stop(): Promise<void> {
    const projectTask = state.sdk?.projectOnly && state.nativeAction === null;
    const nativeTask = state.sdk?.projectOnly && state.nativeAction !== null;
    const projectBuild = projectTask && (state.task === 'check' || state.task === 'build');
    const projectRun = projectTask && (state.task === 'run' || (state.run && !state.run.exit));
    const projectDebug = state.sdk?.projectOnly && (state.task === 'debug' || state.debug.phase !== 'stopped');
    const request = ++runRequest; const version = workspaceVersion;
    const current = () => request === runRequest && version === workspaceVersion;
    nyBuildVersion++;
    if (projectBuild || projectRun || projectDebug || nativeTask) {
      try {
        if (projectDebug) await api().debugStop();
        else if (nativeTask) {
          try { await window.electronAPI.nativeProject.cancel(); }
          finally { await api().stop(); }
        } else if (projectBuild) await window.electronAPI.ny.cancel();
        else await api().stop();
      } catch (error) { if (current()) set({ error: readable(error) }); }
      finally { if (current()) set({ nyBuilding: false, task: null }); }
      return;
    }
    set({ nyBuilding: false, task: null });
    try { await Promise.all([window.electronAPI.ny.cancel(), window.electronAPI.nativeProject?.cancel(), api().stop(), api().debugStop()]); }
    catch (error) { set({ error: readable(error) }); }
  },

  setNyBuilding(nyBuilding: boolean, token?: number): number {
    if (nyBuilding) { nyBuildVersion++; set({ nyBuilding: true }); }
    else if (token === undefined || token === nyBuildVersion) set({ nyBuilding: false });
    return nyBuildVersion;
  },

  toggleBreakpoint(path: string, line: number): void {
    const has = state.breakpoints.some((entry) => entry.file === path && entry.line === line);
    const next = has
      ? state.breakpoints.filter((entry) => !(entry.file === path && entry.line === line))
      : [...state.breakpoints, { file: path, line }];

    set({ breakpoints: next });
    saveBreakpoints(state.root, next);
    // A live session takes them immediately; otherwise they are applied when one starts.
    const version = workspaceVersion;
    if (state.debug.phase !== 'stopped') void api().debugBreakpoints(next).catch((error) => {
      if (version === workspaceVersion && state.debug.phase !== 'stopped') set({ error: readable(error) });
    });
  },

  clearBreakpoints(): void {
    set({ breakpoints: [] });
    saveBreakpoints(state.root, []);
    const version = workspaceVersion;
    if (state.debug.phase !== 'stopped') void api().debugBreakpoints([]).catch((error) => {
      if (version === workspaceVersion && state.debug.phase !== 'stopped') set({ error: readable(error) });
    });
  },

  async debug(): Promise<void> {
    if (state.pendingWorkspace || state.workspaceSwitching || state.workspaceUnavailable || state.busy || state.projectCreating || state.task || state.nyBuilding || state.projectLoading || state.debug.phase !== 'stopped') return;
    const version = workspaceVersion; const request = ++runRequest; const file = active();
    const { project, projectError, sdk, target } = state;
    const kind = nilFileKind(file);
    const directArtifact = sdk?.projectOnly && kind === 'artifact';
    const standaloneJavaScript = !project && !!file && /\.(?:js|mjs|cjs)$/i.test(file.path);
    const current = () => version === workspaceVersion && request === runRequest;
    set({ task: 'debug' });
    try {
      if (!await actions.saveAll() || !current()) return;
      if (projectError && !directArtifact) throw new Error(projectError);
      if (!project && !file) throw new Error('Open a source file or project to debug.');
      if (sdk?.projectOnly && !standaloneJavaScript) {
        if (!directArtifact && !project && kind !== 'source') throw new Error('Open a Ny or Matrix source file or a source-mapped NIL artifact to debug.');
        const available = directArtifact ? sdk.artifactDebug : project ? sdk.debugger : sdk.standaloneDebug;
        if (!available) throw new Error('Set NIL_SDK_PATH to a compatible NIL SDK with nildebugger.');
      }
      if (!directArtifact && project && target !== 'vm') throw new Error('Source debugging uses the NIL VM. Select the VM target to debug.');
      const nilPath = directArtifact ? file?.path : project?.projectFile ?? (sdk?.projectOnly && !standaloneJavaScript ? file?.path : undefined);
      await api().stop();
      if (!current()) return;
      set({ outputEpoch: state.outputEpoch + 1, error: '', run: null, nativeResult: null, nativeAction: null });
      const debugState = nilPath ? await window.electronAPI.nilProject.debug(nilPath, state.breakpoints)
        : await api().debugStart(file!.path, state.breakpoints);
      if (current()) set({ debug: debugState });
    } catch (error) { if (current()) set({ error: readable(error) }); }
    finally { if (current()) set({ task: null }); }
  },

  async step(which: 'resume' | 'stepOver' | 'stepInto' | 'stepOut'): Promise<void> {
    const version = workspaceVersion; const request = runRequest;
    try {
      const debug = await api()[which]();
      if (version === workspaceVersion && request === runRequest) set({ debug });
    } catch (error) {
      if (version === workspaceVersion && request === runRequest) set({ error: readable(error) });
    }
  },

  async debugStop(): Promise<void> {
    runRequest++; set({ task: null });
    try { await api().debugStop(); } catch (error) { set({ error: readable(error) }); }
  },

  async debugPause(): Promise<void> {
    const version = workspaceVersion; const request = runRequest;
    try { const debug = await api().pause(); if (version === workspaceVersion && request === runRequest) set({ debug }); }
    catch (error) { if (version === workspaceVersion && request === runRequest) set({ error: readable(error) }); }
  },

  async selectDebugFrame(frameId: string): Promise<void> {
    const version = workspaceVersion; const request = runRequest;
    try {
      const debug = await api().selectFrame(frameId);
      if (version !== workspaceVersion || request !== runRequest) return;
      set({ debug });
      const frame = debug.frames.find((entry) => entry.id === frameId);
      if (frame?.file && !frame.file.startsWith('/') && !frame.file.startsWith('node:')) {
        await actions.reveal(frame.file, frame.line);
      }
    } catch (error) { set({ error: readable(error) }); }
  },

  clearError(): void {
    set({ error: '' });
  },
};

async function buildTask(mode: 'check' | 'build'): Promise<void> {
  if (state.pendingWorkspace || state.workspaceSwitching || state.workspaceUnavailable || state.task || state.nyBuilding || state.busy || state.projectCreating || state.projectLoading || state.debug.phase !== 'stopped' || (state.run && !state.run.exit)) return;
  const version = workspaceVersion; const token = ++nyBuildVersion;
  const { project, projectError, sdk, target } = state; const file = active();
  const current = () => version === workspaceVersion && token === nyBuildVersion;
  set({ task: mode, nyBuilding: true, error: '', nativeResult: null, nativeAction: null,
    buildOutput: '', buildResult: null, diagnostics: [], outputEpoch: state.outputEpoch + 1 });
  try {
    if (!await actions.saveAll() || !current()) return;
    if (projectError) throw new Error(projectError);
    const source = project?.projectFile ?? (file && nilFileKind(file) === 'source' ? file.path : null);
    if (!source) throw new Error('Open a Ny or Matrix source file, or a NIL Framework project.');
    if (!project && sdk?.projectOnly && !sdk.standaloneBuild) throw new Error('Set NIL_SDK_PATH to a compatible NIL SDK to check or build source files.');
    const checkedBuffers = new Map(state.files.map(file => [file.path, file.saved]));
    const result = project
      ? mode === 'check' ? await window.electronAPI.nilProject.check(project.projectFile) : await window.electronAPI.nilProject.build(project.projectFile, target)
      : await window.electronAPI.ny[mode](source);
    if (!current()) return;
    const fresh = (path?: string) => !path || !state.files.some(file => file.path === path && file.text !== checkedBuffers.get(path));
    set({ buildResult: result, buildOutput: result.output, diagnostics: result.diagnostics.filter(item => fresh(item.path)) });
    for (const open of state.files.filter(file => /\.(ny|matrix|mat)$/i.test(file.path) && file.text === checkedBuffers.get(file.path))) {
      window.dispatchEvent(new CustomEvent('antimatter:ny-diagnostics', { detail: { path: open.path, text: open.text,
        diagnostics: result.diagnostics.filter(item => !item.path || item.path === open.path), origin: 'build' } }));
    }
    if (result.success && mode === 'build') {
      const artifact = !project ? result.artifact : null;
      const prefix = state.root.endsWith('/') ? state.root : `${state.root}/`;
      const relativeArtifact = artifact?.startsWith(prefix) ? artifact.slice(prefix.length) : artifact;
      if (relativeArtifact && !relativeArtifact.startsWith('/')) await reloadChangedParents(relativeArtifact);
      else await actions.reload();
    }
  } catch (error) { if (current()) set({ error: readable(error), buildOutput: readable(error), buildResult: null }); }
  finally { if (current()) set({ task: null, nyBuilding: false }); }
}

/** Subscribes once to the streams the main process pushes. */
function wire(): void {
  if (wired) return;
  wired = true;
  window.electronAPI.nativeProject?.onProgress((progress) => {
    if (state.root === progress.root && state.task && state.nativeAction) set({ buildOutput: (state.buildOutput + progress.output).slice(-2 * 1024 * 1024) });
  });
  window.addEventListener('antimatter:native-diagnostics', event => {
    const detail = (event as CustomEvent<{ path: string; text: string; diagnostics: NyDiagnostic[]; documents?: { path: string; text: string }[] }>).detail;
    if (!detail || state.task || !Array.isArray(detail.diagnostics)) return;
    const file = state.files.find(file => file.path === detail.path);
    if (!file || file.text !== detail.text || (detail.documents && JSON.stringify(nativeAnalysisDocuments()) !== JSON.stringify(detail.documents))) return;
    set({ diagnostics: [...state.diagnostics.filter(item => item.path !== detail.path),
      ...detail.diagnostics.filter(item => !item.path || item.path === detail.path).map(item => ({ ...item, path: item.path ?? detail.path }))] });
  });
  window.addEventListener('antimatter:ny-diagnostics', event => {
    const detail = (event as CustomEvent<{ path: string; text: string; diagnostics: NyDiagnostic[]; origin?: string }>).detail;
    if (!detail || detail.origin === 'build' || state.task || !Array.isArray(detail.diagnostics)) return;
    const file = state.files.find(file => file.path === detail.path);
    if (!file || file.text !== detail.text) return;
    set({ diagnostics: [...state.diagnostics.filter(item => item.path !== detail.path),
      ...detail.diagnostics.filter(item => !item.path || item.path === detail.path).map(item => ({ ...item, path: item.path ?? detail.path }))] });
  });

  window.electronAPI.onEnvironmentExit((exit) => {
    if (exit.source === 'run') {
      if (exit.id) {
        completedRuns.set(exit.id, { code: exit.code, signal: exit.signal });
        if (completedRuns.size > 16) completedRuns.delete(completedRuns.keys().next().value!);
      }
      if (state.run && (!exit.id || exit.id === state.run.id)) set({ run: { ...state.run, exit: { code: exit.code, signal: exit.signal } } });
    }
  });

  window.electronAPI.onDebugState((next) => {
    set({ debug: next });
    // Stopping somewhere is only useful if you are shown where — but only for a file in this
    // tree. A frame inside Node's own module loader is not something to try to open.
    const frame = next.frames.find((entry) => entry.id === next.selectedFrameId) ?? next.frames[0];
    const ours = frame?.file && !frame.file.startsWith('/') && !frame.file.startsWith('node:');
    if (next.phase === 'paused' && ours) void actions.reveal(frame.file, frame.line);
  });
}

export function useEnvironment(): EnvironmentState {
  const snapshot = useSyncExternalStore(subscribe, () => state);
  useEffect(() => {
    wire();
    if (!workspaceContextConfigured && !state.ready && !state.busy) void actions.open(null);
  }, []);
  return snapshot;
}
