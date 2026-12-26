import type {
  DetachedActionRequest, DetachedModelChoice, DetachedShellUpdate, DetachedWindowChange,
  DetachedWindowState, DetachedWindowsAPI,
} from '../api/detachedWindows';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type DetachedPage = Window & { readonly __antimatterDetachedAuthority?: string };
type MainPanelState = { windows: DetachedWindowChange[]; actions: DetachedActionRequest[] };
type PanelReady = DetachedShellUpdate & { toolWindowId: string };

const boundsListeners = new Set<(event: DetachedWindowState) => void>();
const windowListeners = new Set<(event: DetachedWindowChange) => void>();
const actionListeners = new Set<(event: DetachedActionRequest) => void>();
const shellListeners = new Set<(event: DetachedShellUpdate) => void>();
const knownWindows = new Map<string, DetachedWindowChange>();
const knownActions = new Set<string>();
let mainTimer: number | undefined;
let checkingMain = false;
let shellTimer: number | undefined;
let checkingShell = false;
let shellRevision = -1;

const delay = (milliseconds: number) => new Promise<void>(resolve => window.setTimeout(resolve, milliseconds));
const childAuthority = () => (window as DetachedPage).__antimatterDetachedAuthority;

function mainAuthority(): string {
  const token = desktopWindowAuthority();
  if (!token) throw new Error('Detached panels are available from the desktop window.');
  return token;
}

export async function waitForChildAuthority(): Promise<string> {
  const token = childAuthority();
  if (token) return token;
  if (window.location.pathname !== '/detached.html') throw new Error('This page is outside a detached panel.');
  return new Promise<string>((resolve, reject) => {
    const finish = () => {
      const granted = childAuthority();
      if (!granted) return;
      window.clearTimeout(timeout);
      window.removeEventListener('antimatter:detached-ready', finish);
      resolve(granted);
    };
    const timeout = window.setTimeout(() => {
      window.removeEventListener('antimatter:detached-ready', finish);
      reject(new Error('This page has no native detached panel.'));
    }, 22000);
    window.addEventListener('antimatter:detached-ready', finish);
  });
}

function applyMainState(state: MainPanelState): void {
  for (const entry of state.windows) {
    const previous = knownWindows.get(entry.toolWindowId);
    knownWindows.set(entry.toolWindowId, entry);
    if (previous?.kind !== entry.kind && (previous || entry.kind === 'opened')) {
      for (const listener of windowListeners) listener(entry);
    }
    if (entry.kind === 'opened' && JSON.stringify(previous?.bounds) !== JSON.stringify(entry.bounds)) {
      for (const listener of boundsListeners) listener(entry);
    }
  }
  const present = new Set(state.actions.map(action => action.requestId));
  for (const id of knownActions) if (!present.has(id)) knownActions.delete(id);
  for (const action of state.actions) {
    if (knownActions.has(action.requestId)) continue;
    knownActions.add(action.requestId);
    for (const listener of actionListeners) listener(action);
  }
}

const watchingMain = () => boundsListeners.size + windowListeners.size + actionListeners.size > 0;

async function refreshMain(): Promise<void> {
  if (!watchingMain() || checkingMain || !desktopWindowAuthority()) return;
  window.clearTimeout(mainTimer);
  checkingMain = true;
  try { applyMainState(await invoke<MainPanelState>('detached:main-state', mainAuthority())); }
  catch { /* The launcher may be closing. */ }
  finally {
    checkingMain = false;
    if (watchingMain()) mainTimer = window.setTimeout(refreshMain, 220);
  }
}

function watchMain<T>(listeners: Set<(event: T) => void>, listener: (event: T) => void): () => void {
  const first = !watchingMain();
  listeners.add(listener);
  if (first) {
    window.addEventListener('antimatter:desktop-window-ready', refreshMain);
    void refreshMain();
  }
  return () => {
    listeners.delete(listener);
    if (watchingMain()) return;
    window.clearTimeout(mainTimer);
    window.removeEventListener('antimatter:desktop-window-ready', refreshMain);
    knownWindows.clear();
    knownActions.clear();
  };
}

async function ready(): Promise<PanelReady> {
  return invoke<PanelReady>('detached:ready', await waitForChildAuthority());
}

async function refreshShell(): Promise<void> {
  if (!shellListeners.size || checkingShell) return;
  checkingShell = true;
  try {
    const state = await ready();
    if (shellListeners.size && state.revision > shellRevision) {
      shellRevision = state.revision;
      for (const listener of shellListeners) listener(state);
    }
  } catch { /* The content may be closing or opened directly in browser preview. */ }
  finally {
    checkingShell = false;
    if (shellListeners.size) shellTimer = window.setTimeout(refreshShell, 220);
  }
}

async function waitForWindow(id: string, receipt: string, token: string): Promise<DetachedWindowState> {
  for (;;) {
    const result = await invoke<DetachedWindowState | null>('detached:poll', id, receipt, token);
    if (result) return result;
    await delay(140);
  }
}

async function manageWindow(channel: 'close' | 'dock' | 'focus', id: string): Promise<void> {
  const child = childAuthority();
  const token = child ?? mainAuthority();
  const receipt = await invoke<string>(`detached:${channel}`, id, token);
  // Docking and closing revoke the panel token as part of the native operation.
  if (!child || channel === 'focus') await waitForWindow(id, receipt, token);
}

export const detachedWindows: DetachedWindowsAPI = {
  async create(id, bounds) {
    const token = mainAuthority();
    const receipt = await invoke<string>('detached:create', id, bounds ?? null, token);
    return waitForWindow(id, receipt, token);
  },
  close: id => manageWindow('close', id),
  dock: id => manageWindow('dock', id),
  focus: id => manageWindow('focus', id),
  list: () => desktopWindowAuthority() ? invoke('detached:list', mainAuthority()) : Promise.resolve([]),
  ready,
  publishShell: shell => invoke('detached:publish-shell', shell, mainAuthority()),
  async action(action) {
    const token = await waitForChildAuthority();
    const id = await invoke<string>('detached:action', action, token);
    for (;;) {
      const answer = await invoke<{ done: boolean; choice?: DetachedModelChoice | null }>('detached:action-result', id, token);
      if (answer.done) return answer.choice ?? null;
      await delay(300);
    }
  },
  resolveAction: (id, choice) => invoke('detached:resolve-action', id, choice, mainAuthority()),
  onBounds: listener => watchMain(boundsListeners, listener),
  onChanged: listener => watchMain(windowListeners, listener),
  onAction: listener => watchMain(actionListeners, listener),
  onShell(listener) {
    window.clearTimeout(shellTimer);
    shellListeners.add(listener);
    void refreshShell();
    return () => {
      shellListeners.delete(listener);
      if (shellListeners.size) return;
      window.clearTimeout(shellTimer);
      shellRevision = -1;
    };
  },
};
