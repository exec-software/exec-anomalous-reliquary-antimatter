import type { PreviewPageState } from '../../renderer/src/types';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type Rectangle = { x: number; y: number; width: number; height: number };
type PageCommand = 'open' | 'back' | 'forward' | 'reload' | 'close';

let commands = Promise.resolve();
let desiredBounds: Rectangle | null = null;
let deliveredBounds = 'null';
let sendingBounds = false;

const delay = (time: number) => new Promise<void>(resolve => window.setTimeout(resolve, time));

function scope(): string {
  const token = desktopWindowAuthority();
  if (!token) throw new Error('Live preview is available from the Antimatter desktop window.');
  return token;
}

function control(command: PageCommand, ...args: string[]): Promise<void> {
  const next = commands.then(async () => {
    const token = scope();
    const receipt = await invoke<string>(`preview:page:${command}`, ...args, token);
    while (!await invoke<boolean>('preview:page:poll', receipt, token)) await delay(100);
  });
  commands = next.catch(() => undefined);
  return next;
}

async function flushBounds(): Promise<void> {
  if (sendingBounds || !desktopWindowAuthority()) return;
  sendingBounds = true;
  try {
    for (;;) {
      const rectangle = desiredBounds;
      const key = JSON.stringify(rectangle);
      if (key === deliveredBounds) break;
      await invoke('preview:page:bounds', rectangle, scope());
      deliveredBounds = key;
    }
  } catch { /* A detached layout or a closing window may outlive the endpoint. */ }
  finally { sendingBounds = false; }
}

export const previewPage = {
  openPage: (address: string) => control('open', address),
  bounds(rectangle: Rectangle | null) {
    desiredBounds = rectangle;
    void flushBounds();
  },
  back: () => control('back'),
  forward: () => control('forward'),
  reload: () => control('reload'),
  closePage: () => control('close'),
  openPageInBrowser() {
    const token = desktopWindowAuthority();
    return token ? invoke<void>('preview:page:open-browser', token) : undefined;
  },
};

export function observePreviewPage(listener: (state: PreviewPageState) => void): () => void {
  let active = true;
  let pending = false;
  let timer: number | undefined;
  let previous = '';
  const refresh = async () => {
    if (!active || pending || !desktopWindowAuthority()) return;
    window.clearTimeout(timer);
    pending = true;
    try {
      const state = await invoke<PreviewPageState>('preview:page:state', scope());
      const snapshot = JSON.stringify(state);
      if (active && previous !== snapshot) {
        previous = snapshot;
        listener(state);
      }
    } catch { /* The launcher may be closing. */ }
    finally {
      pending = false;
      if (active) timer = window.setTimeout(refresh, 200);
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
