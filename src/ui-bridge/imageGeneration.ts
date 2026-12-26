import type { ImageGenerationAPI, ImageGenerationState } from '../api/imageGeneration';
import { desktopWindowAuthority } from './desktopWindow';
import { emitGeneratedImage, invoke } from './transport';

const listeners = new Set<(state: ImageGenerationState) => void>();
let latest: ImageGenerationState | undefined;
let pending: number | undefined;
let version = 0;

function schedule() {
  if (pending !== undefined || !latest?.jobs.some((job) => job.state === 'running')) return;
  pending = window.setTimeout(() => {
    pending = undefined;
    void generationCall('state').catch(() => schedule());
  }, 300);
}

async function generationCall(action: string, ...args: unknown[]): Promise<ImageGenerationState> {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Open the Antimatter desktop window to generate images.');
  const request = ++version;
  let state: ImageGenerationState;
  try { state = await invoke<ImageGenerationState>(`image-generation:${action}`, authority, ...args); }
  finally { schedule(); }
  if (request !== version) return state;
  const running = latest?.jobs.find((job) => job.state === 'running');
  const completed = running && state.jobs.find((job) => job.id === running.id && job.state === 'completed');
  const changed = JSON.stringify(latest) !== JSON.stringify(state);
  latest = state;
  if (completed) emitGeneratedImage(completed.documentId);
  if (changed) {
    for (const listener of [...listeners]) {
      try { listener(state); }
      catch (error) { queueMicrotask(() => { throw error; }); }
    }
  }
  schedule();
  return state;
}

export const imageGeneration: ImageGenerationAPI = {
  state: () => generationCall('state'),
  configure: (profile) => generationCall('configure', profile),
  start: (request) => generationCall('start', request),
  cancel: (id) => generationCall('cancel', id),
  onChanged(callback) {
    listeners.add(callback);
    schedule();
    return () => { listeners.delete(callback); };
  },
};
