import { useSyncExternalStore } from 'react';
import type {
  GoeticArchiveFilter,
  GoeticBoardView,
  GoeticCard,
  GoeticCardDraft,
  GoeticConnection,
  GoeticIdentity,
  GoeticRevision,
  GoeticUniverse,
} from '../../types';

/**
 * Goetic's state for the panel.
 *
 * A store outside React, like Snitch's, because the panel can be docked or torn off and there is
 * no common ancestor to hang a provider on. Everything here is a cache of what Goetic said:
 * nothing is computed locally that Goetic owns, and every write refetches rather than patching
 * the cache, because the card the agent is also working may have moved since the last read.
 */

export type GoeticTab = 'board' | 'card' | 'settings';

export interface GoeticState {
  connection: GoeticConnection | null;
  identity: GoeticIdentity | null;
  universes: GoeticUniverse[];
  universeId: string | null;
  boardId: string | null;
  view: GoeticBoardView | null;
  selectedId: string | null;
  history: GoeticRevision[];
  archived: GoeticArchiveFilter;
  tab: GoeticTab;
  busy: boolean;
  /** What Goetic refused, in its own words. Never replaced with a friendlier guess. */
  error: string;
  notice: string;
}

const EMPTY: GoeticState = {
  connection: null,
  identity: null,
  universes: [],
  universeId: null,
  boardId: null,
  view: null,
  selectedId: null,
  history: [],
  archived: 'exclude',
  tab: 'board',
  busy: false,
  error: '',
  notice: '',
};

let state = EMPTY;
let boardRequest = 0;
let pendingRequests = 0;
const listeners = new Set<() => void>();

const emit = () => {
  for (const listener of listeners) listener();
};

const set = (patch: Partial<GoeticState>) => {
  state = { ...state, ...patch };
  emit();
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export const useGoetic = (): GoeticState => useSyncExternalStore(subscribe, () => state);

/** The number on the stripe button: active cards, which is what someone wants at a glance. */
export const useGoeticBadge = (): number | null => {
  const { view } = useGoetic();
  if (!view) return null;
  const active = view.cards.filter((card) => !card.archived).length;
  return active > 0 ? active : null;
};

const api = () => window.electronAPI.goetic;

/** Goetic's message is the message. A wrapper that rephrased it would be lying by paraphrase. */
const describe = (cause: unknown): string =>
  cause instanceof Error ? cause.message.replace(/^Error invoking remote method '[^']+':\s*/, '') : String(cause);

async function guard<T>(work: () => Promise<T>): Promise<T | null> {
  pendingRequests += 1;
  set({ busy: true, error: '' });
  try {
    return await work();
  } catch (cause) {
    set({ error: describe(cause) });
    return null;
  } finally {
    pendingRequests -= 1;
    set({ busy: pendingRequests > 0 });
  }
}

export async function loadConnection(): Promise<void> {
  const connection = await guard(() => api().config());
  if (!connection) return;
  set({ connection });
  if (!connection.configured) {
    set({ tab: 'settings', identity: null, universes: [], view: null });
    return;
  }
  await loadIdentity();
  await loadUniverses();
}

async function loadIdentity(): Promise<void> {
  const identity = await guard(() => api().identity());
  if (identity) set({ identity });
}

export async function loadUniverses(): Promise<void> {
  const universes = await guard(() => api().universes());
  if (!universes) return;
  set({ universes });
  if (state.boardId && universes.some((entry) => entry.boards.some((board) => board.id === state.boardId))) {
    await loadBoard(state.universeId!, state.boardId);
    return;
  }
  // Open on the first board the credential can actually see, so the panel is
  // useful without a choice having to be made first.
  const first = universes.find((entry) => entry.boards.length > 0);
  if (first) await loadBoard(first.id, first.boards[0].id);
  else set({ view: null, universeId: null, boardId: null });
}

export async function loadBoard(universeId: string, boardId: string): Promise<void> {
  const changed = state.universeId !== universeId || state.boardId !== boardId;
  set({ universeId, boardId, view: changed ? null : state.view, selectedId: null, history: [], tab: 'board' });
  await refresh();
}

export async function refresh(): Promise<void> {
  if (!state.universeId || !state.boardId) {
    await loadConnection();
    return;
  }
  const request = ++boardRequest;
  const { connection, universeId, boardId, archived } = state;
  const view = await guard(() => api().board(universeId, boardId, archived));
  if (!view || request !== boardRequest || state.connection !== connection) return;
  const selected = state.selectedId && view.cards.some((card) => card.id === state.selectedId) ? state.selectedId : null;
  set({ view, selectedId: selected, tab: selected ? state.tab : 'board' });
}

export async function setArchiveFilter(archived: GoeticArchiveFilter): Promise<void> {
  set({ archived });
  await refresh();
}

export async function select(cardId: string | null): Promise<void> {
  set({ selectedId: cardId, tab: cardId ? 'card' : 'board', history: [], notice: '' });
  if (!cardId || !state.universeId || !state.boardId) return;
  const { connection, universeId, boardId } = state;
  const history = await guard(() => api().history(universeId, boardId, cardId));
  if (history && state.connection === connection && state.universeId === universeId
    && state.boardId === boardId && state.selectedId === cardId) set({ history });
}

export const openTab = (tab: GoeticTab) => set({ tab, notice: '', error: '' });
export const dismissNotice = () => set({ notice: '', error: '' });

/**
 * Saves the connection. An omitted token keeps whatever is stored, so changing the URL does not
 * silently drop the credential; an empty string clears it deliberately.
 */
export async function connect(url: string, token?: string | null): Promise<boolean> {
  const connection = await guard(() => api().connect({ url, token }));
  if (!connection) return false;
  set({
    connection, identity: null, universes: [], view: null, history: [], universeId: null, boardId: null, selectedId: null,
    notice: connection.configured
      ? connection.source === 'session' ? 'Credential saved for this session.' : 'Credential saved.'
      : 'Credential cleared.',
  });
  if (connection.configured) {
    await loadIdentity();
    await loadUniverses();
  } else {
    set({ identity: null, universes: [], view: null, universeId: null, boardId: null });
  }
  return true;
}

async function applyCardChange(
  work: (universeId: string, boardId: string) => Promise<GoeticCard>,
  notice: (card: GoeticCard) => string,
  selectResult = true,
): Promise<GoeticCard | null> {
  const { connection, universeId, boardId, archived, selectedId } = state;
  if (!universeId || !boardId || !state.view || state.busy) return null;
  const current = () => state.connection === connection && state.universeId === universeId
    && state.boardId === boardId && state.archived === archived;
  const saved = await guard(() => work(universeId, boardId));
  if (!saved || !current() || state.selectedId !== selectedId) return saved;

  await refresh();
  if (!current()) return saved;
  if (selectResult && state.view?.cards.some((card) => card.id === saved.id)) {
    await select(saved.id);
  } else {
    await select(null);
  }
  if (current()) set({ notice: notice(saved) });
  return saved;
}

export function createCard(draft: GoeticCardDraft): Promise<GoeticCard | null> {
  return applyCardChange(
    (universeId, boardId) => api().createCard(universeId, boardId, draft),
    (card) => `Created "${card.title}" in ${card.stageName}.`,
  );
}

export async function moveCard(card: GoeticCard, stage: number, handoff: string, evidence?: string): Promise<boolean> {
  return (await applyCardChange(
    (universeId, boardId) => api().moveCard(universeId, boardId, card.id, card.revision, stage, handoff, evidence),
    (moved) => `Moved to ${moved.stageName}.`,
  )) !== null;
}

export async function updateCard(card: GoeticCard, patch: Partial<GoeticCardDraft>): Promise<boolean> {
  return (await applyCardChange(
    (universeId, boardId) => api().updateCard(universeId, boardId, card.id, card.revision, patch),
    () => 'Saved.',
  )) !== null;
}

export async function setArchived(card: GoeticCard, archived: boolean): Promise<boolean> {
  return (await applyCardChange(
    (universeId, boardId) => api().setArchived(universeId, boardId, card.id, card.revision, archived),
    () => archived ? 'Archived. Its history is kept and it can be restored.' : 'Restored.',
    !archived,
  )) !== null;
}
