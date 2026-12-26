import type { LambdaRelayAPI, Relayed, RelayStatus } from '../api/lambdaRelay';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

const listeners = new Set<(value: Relayed) => void>();
let polling = false;

async function receive() {
  if (polling) return;
  polling = true;
  try {
    while (listeners.size) {
      const owner = desktopWindowAuthority();
      if (owner) {
        try {
          const values = await invoke<Relayed[]>('lambda-relay:receive', owner);
          for (const item of values) for (const listener of listeners) listener(item);
        } catch {
          // The desktop may be reconnecting after the local service restarts.
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      }
      await new Promise(resolve => setTimeout(resolve, document.hidden ? 700 : 160));
    }
  } finally { polling = false; }
}

export const lambdaRelay: LambdaRelayAPI = {
  async send(value) {
    const owner = desktopWindowAuthority();
    if (owner) await invoke('lambda-relay:send', owner, value).catch(() => undefined);
  },
  async status() {
    const owner = desktopWindowAuthority();
    if (owner) return invoke<RelayStatus>('lambda-relay:status', owner);
    return { role: 'alone', instance: 'browser', peers: 0, trouble: 'Cross-instance relays require a desktop window.' };
  },
  listen(callback) {
    listeners.add(callback);
    void receive();
    return () => { listeners.delete(callback); };
  },
};
