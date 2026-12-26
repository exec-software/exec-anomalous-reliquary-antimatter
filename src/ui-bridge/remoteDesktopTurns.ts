import type { RemoteDesktopSteeringIdentity, RemoteDesktopTurnIdentity, RemoteDesktopTurnsSnapshot } from '../api/remoteDesktopTurns';
import { desktopWindowAuthority, waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

export async function readRemoteDesktopTurns(): Promise<RemoteDesktopTurnsSnapshot> {
  const owner = desktopWindowAuthority();
  if (owner) return invoke('chat:remote-turns-get', owner);
  const native = (window as Window & { webkit?: { messageHandlers?: { nilwebview?: unknown } } })
    .webkit?.messageHandlers?.nilwebview;
  if (!native) return { revision: 0, turns: [] };
  return invoke('chat:remote-turns-get', await waitForDesktopWindowAuthority());
}

export function stopRemoteDesktopTurn(runId: string, { threadId, responseMessageId }: RemoteDesktopTurnIdentity): Promise<boolean> {
  const owner = desktopWindowAuthority();
  return owner ? invoke('chat:remote-turns-stop', owner, threadId, runId, responseMessageId) : Promise.resolve(false);
}

const steeringRequests = new Map<string, Promise<boolean>>();

export function steerRemoteDesktopTurn(
  runId: string, { threadId, responseMessageId, noteId }: RemoteDesktopSteeringIdentity,
  action: 'queue' | 'send' | 'cancel', note = '', voice?: { page: string; sessionId: string },
): Promise<boolean> {
  const owner = desktopWindowAuthority();
  if (!owner) return Promise.resolve(false);
  const previous = steeringRequests.get(runId) ?? Promise.resolve(false);
  const current = previous.catch(() => false).then(() => voice
    ? invoke<boolean>('chat:remote-turns-voice-guide', owner, threadId, runId, responseMessageId, noteId, action, note, voice.page, voice.sessionId)
    : invoke<boolean>('chat:remote-turns-steer', owner, threadId, runId, responseMessageId, noteId, action, note));
  steeringRequests.set(runId, current);
  const release = () => { if (steeringRequests.get(runId) === current) steeringRequests.delete(runId); };
  void current.then(release, release);
  return current;
}

export function observeRemoteDesktopTurns(listener: (snapshot: RemoteDesktopTurnsSnapshot) => void): () => void {
  let revision = -1;
  let timer: number | undefined;
  let stopped = false;
  let started = false;

  const poll = async () => {
    const owner = desktopWindowAuthority();
    let delay = 1000;
    try {
      if (!owner) return;
      const snapshot = await invoke<RemoteDesktopTurnsSnapshot>('chat:remote-turns-get', owner);
      if (snapshot.turns.length) delay = 500;
      if (!stopped && snapshot.revision > revision) {
        revision = snapshot.revision;
        listener(snapshot);
      }
    } catch {
      // Retry without discarding the last confirmed ownership state.
    } finally {
      if (!stopped) timer = window.setTimeout(() => void poll(), delay);
    }
  };

  const start = () => {
    if (started || !desktopWindowAuthority()) return;
    started = true;
    void poll();
  };
  window.addEventListener('antimatter:desktop-window-ready', start);
  start();
  return () => {
    stopped = true;
    window.removeEventListener('antimatter:desktop-window-ready', start);
    window.clearTimeout(timer);
  };
}
