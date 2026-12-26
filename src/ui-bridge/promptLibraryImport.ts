import type { PromptLibraryImportPreview, PromptLibraryMigrationAPI } from '../api/promptLibrary';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

const authority = () => waitForDesktopWindowAuthority('Open Prompt Studio in the Antimatter desktop window.');

export const promptLibraryMigration: PromptLibraryMigrationAPI = {
  async choose(signal) {
    const owner = await authority();
    if (signal?.aborted) return null;
    const receipt = await invoke<string>('prompt-library:import-choose', owner);
    const until = Date.now() + 300_000;
    try {
      while (!signal?.aborted && Date.now() < until) {
        const reply = await invoke<{ done: boolean; preview?: PromptLibraryImportPreview | null }>(
          'prompt-library:import-poll', owner, receipt,
        );
        if (reply.done && !signal?.aborted) return reply.preview ?? null;
        await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
      }
      if (!signal?.aborted) throw new Error('The prompt library file chooser expired.');
      return null;
    } finally {
      if (signal?.aborted || Date.now() >= until) {
        void invoke('prompt-library:import-discard', owner, receipt).catch(() => {});
      }
    }
  },
  async commit(receipt, selected) {
    return invoke('prompt-library:import-commit', await authority(), receipt, selected);
  },
  async discard(receipt) {
    return invoke('prompt-library:import-discard', await authority(), receipt);
  },
};
