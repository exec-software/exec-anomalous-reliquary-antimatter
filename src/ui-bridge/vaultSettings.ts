import type { VaultEntryInput, VaultStatus } from '../main/vault/store';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type PendingStatus = VaultStatus & { checking: boolean };
type SaveStart = { receipt: string; status: null } | { receipt: null; status: VaultStatus };

const pause = () => new Promise<void>((resolve) => window.setTimeout(resolve, 140));
const owner = () => waitForDesktopWindowAuthority('Open Vault settings in the Antimatter desktop window.');

async function status(): Promise<VaultStatus> {
  const authority = await owner();
  const end = performance.now() + 7000;
  for (;;) {
    const state = await invoke<PendingStatus>('vault:status', authority);
    if (!state.checking || performance.now() >= end) return state;
    await pause();
  }
}

async function save(input: VaultEntryInput): Promise<VaultStatus> {
  const authority = await owner();
  const result = await invoke<SaveStart>('vault:save', authority, input);
  if (result.receipt === null) return result.status;
  const end = performance.now() + 10000;
  while (performance.now() < end) {
    const state = await invoke<VaultStatus | null>('vault:poll', authority, result.receipt);
    if (state) return state;
    await pause();
  }
  throw new Error('The keyring did not finish saving the credential. Reopen the Vault to check its status.');
}

export const vaultSettings = {
  status,
  save,
  setEnabled: async (enabled: boolean): Promise<VaultStatus> => invoke('vault:set-enabled', await owner(), enabled),
  remove: async (tag: string): Promise<VaultStatus> => invoke('vault:remove', await owner(), tag),
};
