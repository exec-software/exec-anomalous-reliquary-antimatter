import {
  INFERENCE_PLAYGROUND_POLL,
  INFERENCE_PLAYGROUND_RUN,
  INFERENCE_PLAYGROUND_STOP,
  type InferencePlaygroundApi,
  type InferencePlaygroundOutcome,
  type InferencePlaygroundRequest,
} from '../api/inferencePlayground';
import { registerDesktopPage } from './chat';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

const starts = new Map<string, Promise<readonly [string, string]>>();

async function start(id: string, request: InferencePlaygroundRequest) {
  const owner = await waitForDesktopWindowAuthority();
  const page = await registerDesktopPage();
  if (!page) throw new Error('Open Inference Playground in the main Antimatter window.');
  await invoke(INFERENCE_PLAYGROUND_RUN, owner, page, id, request);
  return [owner, page] as const;
}

export const inferencePlayground: InferencePlaygroundApi = {
  async run(id, request) {
    const starting = start(id, request);
    starts.set(id, starting);
    try {
      const [owner, page] = await starting;
      for (;;) {
        const outcome = await invoke<InferencePlaygroundOutcome | null>(INFERENCE_PLAYGROUND_POLL, owner, page, id);
        if (outcome) {
          if ('error' in outcome) throw new Error(outcome.error);
          return outcome.result;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 180));
      }
    } finally {
      starts.delete(id);
    }
  },
  async stop(id) {
    const scope = await starts.get(id)?.catch(() => undefined);
    return scope ? invoke(INFERENCE_PLAYGROUND_STOP, ...scope, id) : false;
  },
};
