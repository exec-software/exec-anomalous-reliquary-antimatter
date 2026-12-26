import type { ModelProfilesImportPreview, SourceImportPreview, SourceMigrationAPI } from '../api/sourceImport';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

const authority = () => waitForDesktopWindowAuthority('Open Models in the Antimatter desktop window.');

export const sourceMigration: SourceMigrationAPI = {
  async choose(signal, profiles) {
    const owner = await authority();
    if (signal.aborted) return null;
    const receipt = await invoke<string>(profiles ? 'providers:import-v55-profiles-choose' : 'providers:import-v55-choose', owner);
    const until = Date.now() + 300_000;
    try {
      while (!signal.aborted && Date.now() < until) {
        const reply = await invoke<{ done: boolean; preview?: SourceImportPreview | ModelProfilesImportPreview | null }>(
          'providers:import-v55-poll', owner, receipt,
        );
        if (reply.done && !signal.aborted) return reply.preview ?? null;
        await new Promise<void>(resolve => window.setTimeout(resolve, 150));
      }
      if (!signal.aborted) throw new Error('The v55 source folder chooser expired.');
      return null;
    } finally {
      if (signal.aborted || Date.now() >= until) {
        void invoke('providers:import-v55-discard', owner, receipt).catch(() => {});
      }
    }
  },
  async commit(receipt, selected, restoreChoice) {
    return invoke('providers:import-v55-commit', await authority(), receipt, { selected, restoreChoice });
  },
  async commitProfiles(receipt, selected) {
    return invoke('providers:import-v55-profiles-commit', await authority(), receipt, { selected });
  },
  async importLibraryOrder(file) {
    return invoke('library:order-import-v55', await authority(), file);
  },
  async discard(receipt) {
    return invoke('providers:import-v55-discard', await authority(), receipt);
  },
  async enable(id, baseUrl, protocol) {
    return invoke('providers:import-v55-enable', await authority(), id, baseUrl, protocol);
  },
};
