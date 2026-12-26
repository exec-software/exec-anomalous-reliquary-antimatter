import type { DesktopPreferences, DesktopWindowState, WindowAction } from '../api/desktopPreferences';
import { emitDesktopPreferences, invoke } from './transport';

type DesktopWindow = Window & {
  readonly __antimatterWindowAuthority?: string;
  readonly __antimatterClientChrome?: boolean;
};

export function desktopWindowAuthority(): string | undefined {
  return (window as DesktopWindow).__antimatterWindowAuthority;
}

export async function waitForDesktopWindowAuthority(detail = 'Open the Antimatter desktop window.'): Promise<string> {
  const granted = desktopWindowAuthority();
  if (granted) return granted;
  const native = (window as Window & { webkit?: { messageHandlers?: { nilwebview?: unknown } } }).webkit?.messageHandlers?.nilwebview;
  if (!native) throw new Error(detail);
  return new Promise((resolve, reject) => {
    const ready = () => {
      const token = desktopWindowAuthority();
      if (!token) return;
      window.clearTimeout(timer);
      window.removeEventListener('antimatter:desktop-window-ready', ready);
      resolve(token);
    };
    const timer = window.setTimeout(() => {
      window.removeEventListener('antimatter:desktop-window-ready', ready);
      reject(new Error('Could not connect to the Antimatter desktop window.'));
    }, 8000);
    window.addEventListener('antimatter:desktop-window-ready', ready);
  });
}

export function desktopClientChromeRequested(): boolean {
  return (window as DesktopWindow).__antimatterClientChrome === true;
}

function authorityArgument(): [] | [string] {
  const token = desktopWindowAuthority();
  return token ? [token] : [];
}

export function updateDesktopPreferences(patch: Partial<DesktopPreferences>): Promise<DesktopPreferences> {
  return invoke('desktop:update', patch, ...authorityArgument());
}

export async function importV55DesktopSettings(file: File): Promise<DesktopPreferences> {
  if (file.size > 1024 * 1024) throw new Error('Choose a desktop.json file no larger than 1 MiB.');
  let parsed: unknown;
  try {
    parsed = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()));
  } catch {
    throw new Error('Choose a readable desktop.json file from Antimatter v55.');
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Choose a desktop.json file from Antimatter v55.');
  }
  const document = parsed as Record<string, unknown>;
  const fields = ['version', 'windowStyle', 'alwaysOnTop', 'sendClickModifier', 'hotkeys'];
  const settings = Object.fromEntries(fields.filter((key) => Object.hasOwn(document, key)).map((key) => [key, document[key]]));
  return invoke('desktop:import-v55', settings, ...authorityArgument());
}

export function readDesktopWindow(): Promise<DesktopWindowState> {
  return invoke('desktop:window-state', ...authorityArgument());
}

export async function actOnDesktopWindow(action: WindowAction): Promise<DesktopWindowState> {
  const state = await invoke<DesktopWindowState>('desktop:window-action', action, ...authorityArgument());
  if (action === 'toggle-always-on-top') {
    void invoke<DesktopPreferences>('desktop:get').then(emitDesktopPreferences).catch(() => {});
  }
  return state;
}

export function observeDesktopWindow(callback: (state: DesktopWindowState) => void): () => void {
  let active = true;
  let pending = false;
  let timer: number | undefined;
  let previous = '';
  const refresh = async () => {
    if (!active || pending || !authorityArgument().length) return;
    pending = true;
    try {
      const state = await readDesktopWindow();
      const snapshot = JSON.stringify(state);
      if (active && snapshot !== previous) {
        previous = snapshot;
        callback(state);
      }
    } catch { /* The window may be closing while an observation is in flight. */ }
    finally {
      pending = false;
      if (active) timer = window.setTimeout(refresh, 600);
    }
  };
  window.addEventListener('antimatter:desktop-window-ready', refresh);
  void refresh();
  return () => {
    active = false;
    window.clearTimeout(timer);
    window.removeEventListener('antimatter:desktop-window-ready', refresh);
  };
}
