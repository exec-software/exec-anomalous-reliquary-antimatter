import type { ProfileMigrationAPI, ProfileMigrationSelection } from '../api/profileMigration';
import { registerDesktopPage } from './chat';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

async function call<T>(action: string, ...args: string[]): Promise<T> {
  const owner = await waitForDesktopWindowAuthority('Open profile migration in the Antimatter desktop window.');
  const page = await registerDesktopPage();
  if (!page) throw new Error('Open profile migration in the current Antimatter desktop page.');
  return invoke<T>(`profile-migration:${action}`, owner, page, ...args);
}

async function preview<T>(action: string, receipt: string): Promise<T | null> {
  const reply = await call<{ preview: T | null }>(action, receipt);
  return reply.preview;
}

export const profileMigration: ProfileMigrationAPI = {
  async choose(signal) {
    if (signal.aborted) return null;
    const receipt = await call<string>('choose');
    const until = Date.now() + 300_000;
    try {
      while (!signal.aborted && Date.now() < until) {
        const reply = await call<{ done: boolean; selection?: ProfileMigrationSelection | null }>('poll', receipt);
        if (reply.done && !signal.aborted) return reply.selection ?? null;
        await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
      }
      if (!signal.aborted) throw new Error('The Antimatter profile folder chooser expired.');
      return null;
    } finally {
      if (signal.aborted || Date.now() >= until) void call('discard', receipt).catch(() => {});
    }
  },
  discard: (receipt) => call('discard', receipt),
  async settings(receipt, section) {
    const contents = await call<string>('settings', receipt, section);
    const filename = {
      appearance: 'appearance.json', desktop: 'desktop.json', person: 'user.json',
      assistant: 'setup.json', notifications: 'notifications.json', libraryOrder: 'library-order.json',
    }[section];
    return new File([contents], filename, { type: 'application/json' });
  },
  sources: (receipt, profiles) => preview(profiles ? 'models' : 'sources', receipt),
  chats: (receipt) => call('chats', receipt),
  sidebar: (receipt, batchId) => call('sidebar', receipt, batchId),
  prompts: (receipt) => preview('prompts', receipt),
  agents: (receipt) => call('agents', receipt),
  agent: (receipt, name) => call('agent', receipt, name),
};
