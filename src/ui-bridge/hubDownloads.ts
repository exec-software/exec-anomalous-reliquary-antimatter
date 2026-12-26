import type { HubDownload } from '../../renderer/src/types';
import { invoke } from './transport';

type DownloadListener = (downloads: HubDownload[]) => void;

const listeners = new Set<DownloadListener>();
let snapshot: HubDownload[] | undefined;
let serial = 0;
let timer: number | undefined;
let reading = false;

function publish(downloads: HubDownload[]) {
  serial += 1;
  if (!downloads.length && snapshot?.length === 0) return;
  snapshot = downloads;
  listeners.forEach((listener) => listener(downloads));
}

async function refresh() {
  timer = undefined;
  reading = true;
  const before = serial;
  try {
    const downloads = await invoke<HubDownload[]>('hub:downloads');
    if (before === serial) publish(downloads);
  } catch {
    // The next read can recover when the owning server becomes available again.
  } finally {
    reading = false;
    if (listeners.size) {
      const busy = snapshot?.some(({ state }) => state === 'queued' || state === 'downloading');
      timer = window.setTimeout(refresh, document.hidden ? 4000 : busy ? 350 : 2500);
    }
  }
}

export function subscribeHubDownloads(listener: DownloadListener): () => void {
  listeners.add(listener);
  if (snapshot) listener(snapshot);
  if (!reading && timer === undefined) void refresh();
  return () => {
    listeners.delete(listener);
    if (!listeners.size && timer !== undefined) {
      window.clearTimeout(timer);
      timer = undefined;
    }
  };
}

export async function changeHubDownloads(operation: string, ...args: unknown[]): Promise<HubDownload[]> {
  const next = await invoke<HubDownload[]>(operation, ...args);
  publish(next);
  if (listeners.size && !reading) {
    if (timer !== undefined) window.clearTimeout(timer);
    void refresh();
  }
  return next;
}
