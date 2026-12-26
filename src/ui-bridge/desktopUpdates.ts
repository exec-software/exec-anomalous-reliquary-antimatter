import type { UpdateState } from '../../renderer/src/types';
import { desktopWindowAuthority } from './desktopWindow';
import { emitUpdateRestartReleased, emitUpdateRestartRequested, invoke } from './transport';

const listeners = new Set<(state: UpdateState) => void>();
type RestartRequest = { requestId: string; version: string };
type DesktopUpdateState = UpdateState & { restartRequest?: RestartRequest | null };
let update: UpdateState | undefined;
let timer: number | undefined;
let latestCall = 0;
let lastRestartReceipt = '';

function schedule() {
  if (timer !== undefined || !listeners.size || !update) return;
  const busy = ['checking', 'downloading', 'installing'].includes(update.status) || update.restart.pending;
  if (!busy && !update.feed.configured) return;
  timer = window.setTimeout(() => {
    timer = undefined;
    void readUpdateState().catch(schedule);
  }, busy ? 450 : 15000);
}

function owner(): string {
  const authority = desktopWindowAuthority();
  if (!authority) throw new Error('Open the Antimatter desktop window to change update settings.');
  return authority;
}

function prepareRestart(request: RestartRequest) {
  if (lastRestartReceipt === request.requestId) return;
  lastRestartReceipt = request.requestId;
  emitUpdateRestartRequested(request);
  window.setTimeout(() => emitUpdateRestartReleased(request.requestId), 19000);
}

function publish(state: DesktopUpdateState): UpdateState {
  update = state;
  listeners.forEach((listener) => listener(state));
  if (state.restartRequest && listeners.size) prepareRestart(state.restartRequest);
  schedule();
  return state;
}

async function readUpdateState() {
  const call = ++latestCall;
  const authority = desktopWindowAuthority();
  const next = authority
    ? await invoke<DesktopUpdateState>('updates:state', authority)
    : await invoke<DesktopUpdateState>('updates:state');
  return call === latestCall ? publish(next) : update ?? next;
}

async function act(channel: string, ...args: unknown[]): Promise<UpdateState> {
  const call = ++latestCall;
  const next = await invoke<DesktopUpdateState>(channel, owner(), ...args);
  return call === latestCall ? publish(next) : update ?? next;
}

async function chooseFeed(): Promise<UpdateState | null> {
  const authority = owner();
  const receipt = await invoke<string>('updates:choose-feed', authority);
  const deadline = performance.now() + 300000;
  while (performance.now() < deadline) {
    const result = await invoke<{ done: boolean; root: UpdateState | null }>('updates:poll-feed', authority, receipt);
    if (result.done) {
      return result.root ? publish(result.root) : null;
    }
    await new Promise<void>((resolve) => window.setTimeout(resolve, 200));
  }
  throw new Error('The release folder chooser expired. Choose a folder again.');
}

async function restart(): Promise<boolean> {
  const request = await invoke<RestartRequest>('updates:restart', owner());
  prepareRestart(request);
  return true;
}

window.addEventListener('antimatter:recovery-restart-prepare', (event) => {
  const authority = desktopWindowAuthority();
  if (!authority || !(event instanceof CustomEvent) || typeof event.detail !== 'string') return;
  void invoke<DesktopUpdateState>('updates:state', authority).then((state) => {
    const request = state.restartRequest;
    if (request && request.requestId === event.detail) prepareRestart(request);
  }).catch(() => {});
});

export function subscribeDesktopUpdates(callback: (state: UpdateState) => void) {
  listeners.add(callback);
  schedule();
  return () => {
    listeners.delete(callback);
    if (!listeners.size && timer !== undefined) {
      window.clearTimeout(timer);
      timer = undefined;
    }
  };
}

export const desktopUpdates = {
  state: readUpdateState,
  check: () => act('updates:check'),
  apply: () => act('updates:apply'),
  restart,
  restartPrepared: (requestId: string, blockers: string[]) =>
    invoke<boolean>('updates:restartPrepared', owner(), requestId, blockers),
  setAutomatic: (automatic: boolean) => act('updates:setAutomatic', automatic),
  setFeed: (path: string | null) => act('updates:setFeed', path),
  chooseFeed,
};
