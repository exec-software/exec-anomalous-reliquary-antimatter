import type { DesktopNotificationTarget, NotificationPlan, NotificationSettings, NotificationsAPI } from '../api/notifications';
import { desktopWindowAuthority } from './desktopWindow';
import { blobDataUrl, emitNotificationSettings, invoke, subscribe } from './transport';

function authorityArgument(): [] | [string] {
  const authority = desktopWindowAuthority();
  return authority ? [authority] : [];
}

async function chooseSound(): Promise<NotificationSettings | null> {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Choose a custom sound in the Antimatter desktop window.');
  const receipt = await invoke<string>('notifications:chooseSound', authority);
  for (;;) {
    const result = await invoke<{ done: false } | { done: true; settings: NotificationSettings | null }>(
      'notifications:pollSound', receipt, authority,
    );
    if (result.done) {
      if (result.settings) emitNotificationSettings(result.settings);
      return result.settings;
    }
    await new Promise<void>((resolve) => window.setTimeout(resolve, 180));
  }
}

async function soundData(): Promise<{ dataUrl: string; mime: string } | null> {
  const response = await fetch('/api/bridge', {
    method: 'POST',
    mode: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'audio/*, application/json' },
    body: JSON.stringify({ channel: 'notifications:soundData', args: [] }),
  });
  const mime = response.headers.get('Content-Type') ?? '';
  if (!response.ok) throw new Error('The notification sound could not be read.');
  if (!mime.startsWith('audio/')) return null;
  const audio = await response.blob();
  const dataUrl = await blobDataUrl(audio);
  return { dataUrl, mime };
}

function observeActivation(callback: (event: DesktopNotificationTarget) => void): () => void {
  let alive = true;
  let pending = false;
  let timer: number | undefined;
  const poll = async () => {
    window.clearTimeout(timer);
    const authority = desktopWindowAuthority();
    if (!alive || pending || !authority) return;
    pending = true;
    let activated = false;
    try {
      const event = await invoke<DesktopNotificationTarget | null>('notifications:pollActivate', authority);
      if (alive && event) {
        activated = true;
        callback(event);
      }
    } catch { /* The native window may be closing or disconnected. */ }
    finally {
      pending = false;
      if (alive) timer = window.setTimeout(poll, activated ? 0 : 400);
    }
  };
  window.addEventListener('antimatter:desktop-window-ready', poll);
  void poll();
  return () => {
    alive = false;
    window.clearTimeout(timer);
    window.removeEventListener('antimatter:desktop-window-ready', poll);
  };
}

export const notificationsBridge: NotificationsAPI = {
  get: () => invoke<NotificationSettings>('notifications:get'),
  availability: () => invoke('notifications:availability', ...authorityArgument()),
  update: (patch) => invoke<NotificationSettings>('notifications:update', patch),
  chooseSound,
  clearSound: () => invoke<NotificationSettings>('notifications:clearSound'),
  soundData,
  turnFinished: (turn) => invoke<NotificationPlan>(
    'notifications:turnFinished', turn, document.visibilityState === 'visible' && document.hasFocus(), ...authorityArgument(),
  ),
  onChanged: (callback) => subscribe('notifications:changed', callback),
  onActivate: observeActivation,
};
