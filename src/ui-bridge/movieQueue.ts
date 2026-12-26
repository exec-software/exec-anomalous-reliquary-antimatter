import { bindingProblem, type GeneratorBinding, type GeneratorQueueState } from '../api/generators';
import { generatorSpec } from '../api/universeCatalog';
import type { UniverseGeneratorView, UniversesAPI } from '../api/universes';
import { desktopWindowAuthority } from './desktopWindow';
import { emitMovieChanged, invoke } from './transport';

const listeners = new Set<(queue: GeneratorQueueState) => void>();
let queue: GeneratorQueueState | undefined;
let timer: number | undefined;

function owner(): string {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Open the Antimatter desktop window to render a movie.');
  return authority;
}

async function generatorViews(): Promise<UniverseGeneratorView[]> {
  const bindings = await invoke<GeneratorBinding[]>('generators:bindings', owner());
  return bindings.flatMap((binding) => {
    const spec = generatorSpec(binding.generatorId);
    return spec ? [{ spec, binding, problem: bindingProblem(spec, binding) }] : [];
  });
}

function schedule() {
  if (timer !== undefined || !listeners.size || !queue?.jobs.some((job) => job.state === 'queued' || job.state === 'running')) return;
  timer = window.setTimeout(() => {
    timer = undefined;
    void queueCall('generators:jobs').catch(() => schedule());
  }, 500);
}

async function queueCall(channel: string, ...args: unknown[]): Promise<GeneratorQueueState> {
  const state = await invoke<GeneratorQueueState>(channel, owner(), ...args);
  if (!queue || state.revision > queue.revision) {
    const before = queue;
    queue = state;
    listeners.forEach((listener) => listener(state));
    if (before) {
      const finished = new Set(before.jobs.filter((job) => job.state === 'done').map((job) => job.id));
      const productions = new Set(state.jobs.flatMap((job) =>
        job.state === 'done' && job.productionId && !finished.has(job.id) ? [job.productionId] : [],
      ));
      productions.forEach(emitMovieChanged);
    }
  }
  schedule();
  return queue;
}

export const movieQueue: Pick<UniversesAPI, 'generators' | 'bindGenerator' | 'jobs' | 'queue' | 'cancel' | 'clearFinished' | 'removeOneOff' | 'onQueueChanged'> = {
  generators: async () => desktopWindowAuthority() ? generatorViews() : [],
  bindGenerator: async (id, patch) => {
    await invoke('universes:bindGenerator', owner(), id, patch);
    return generatorViews();
  },
  jobs: () => queueCall('generators:jobs'),
  queue: (request) => queueCall('generators:queue', request),
  cancel: (jobId) => queueCall('generators:cancel', jobId),
  clearFinished: () => queueCall('generators:clearFinished'),
  removeOneOff: (takeId) => queueCall('generators:removeOneOff', takeId),
  onQueueChanged(listener) {
    listeners.add(listener);
    schedule();
    return () => {
      listeners.delete(listener);
      if (!listeners.size && timer !== undefined) {
        window.clearTimeout(timer);
        timer = undefined;
      }
    };
  },
};
