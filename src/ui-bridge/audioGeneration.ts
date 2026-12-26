import type { AudioGenerationAPI, AudioGenerationState } from '../api/audioGeneration';
import { desktopWindowAuthority } from './desktopWindow';
import { emitAudioChanged, invoke } from './transport';

const listeners = new Set<(state: AudioGenerationState) => void>();
let snapshot: AudioGenerationState | undefined;
let timer: number | undefined;
let requestVersion = 0;

function scheduleRead() {
  if (timer !== undefined || !snapshot?.jobs.some((job) => job.state === 'running')) return;
  timer = window.setTimeout(() => {
    timer = undefined;
    void callGeneration('state').catch(() => scheduleRead());
  }, 400);
}

async function callGeneration(action: string, ...args: unknown[]): Promise<AudioGenerationState> {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Open the Antimatter desktop window to generate audio.');
  const version = ++requestVersion;
  let next: AudioGenerationState;
  try {
    next = await invoke<AudioGenerationState>(`audio-generation:${action}`, authority, ...args);
  } finally {
    scheduleRead();
  }
  if (version !== requestVersion) return next;
  const active = snapshot?.jobs.find((job) => job.state === 'running');
  const delivered = active && next.jobs.find((job) => job.id === active.id && job.state === 'completed');
  const changed = JSON.stringify(snapshot) !== JSON.stringify(next);
  snapshot = next;
  if (delivered) emitAudioChanged(delivered.request.documentId);
  if (changed) {
    for (const listener of [...listeners]) {
      try { listener(next); }
      catch (error) { queueMicrotask(() => { throw error; }); }
    }
  }
  scheduleRead();
  return next;
}

export const audioGeneration: AudioGenerationAPI = {
  state: () => callGeneration('state'),
  configure: (profile) => callGeneration('configure', profile),
  start: (request) => callGeneration('start', request),
  cancel: (id) => callGeneration('cancel', id),
  onChanged(listener) {
    listeners.add(listener);
    scheduleRead();
    return () => { listeners.delete(listener); };
  },
};
