import type { Production, ProductionSummary } from '../api/movie';
import { normalizeLayout, type MovieAPI, type UniverseLayoutPatch } from '../api/universes';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke, subscribe } from './transport';

function movieOwner(): string {
  const owner = desktopWindowAuthority();
  if (!owner) throw new Error('Open the Antimatter desktop window to use Movie.');
  return owner;
}

export async function readMovieLayout(patch?: UniverseLayoutPatch) {
  const owner = movieOwner();
  const settings = patch === undefined
    ? await invoke('movie:layout', owner)
    : await invoke('movie:layout', owner, patch);
  return normalizeLayout(settings, 'movie');
}

const recentFirst = (rows: ProductionSummary[]) =>
  rows.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));

export function adoptMovieOneOff(takeId: string, productionId: string): Promise<Production> {
  return invoke('movie:adopt-one-off', movieOwner(), productionId, takeId);
}

export const movieWorkbench: MovieAPI = {
  list: async () => recentFirst(await invoke<ProductionSummary[]>('movie:list', movieOwner())),
  create: (title) => invoke<Production>('movie:create', movieOwner(), title),
  read: (id) => invoke<Production>('movie:read', movieOwner(), id),
  videoUrl: (productionId, shotId, takeId) => invoke('movie:video-url', movieOwner(), productionId, shotId, takeId),
  edit: (id, edits) => invoke<Production>('movie:edit', movieOwner(), id, edits),
  remove: async (id) => recentFirst(await invoke<ProductionSummary[]>('movie:remove', movieOwner(), id)),
  onChanged: (callback) => subscribe('movie:changed', callback),
};
