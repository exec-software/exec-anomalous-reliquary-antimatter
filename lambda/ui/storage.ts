import { invoke } from '../../src/ui-bridge/transport';
import { showToast } from '../../renderer/src/toasts';

// Native WebKit uses an ephemeral session. Scope and storage belong to the
// Matrix host, independent of the browser origin, port and renderer lifetime.
const values = new Map<string, string>();
const belongs = (key: string) => /^antimatter\.(lambda|hazmat)\.[a-zA-Z0-9.-]+$/.test(key);
type Snapshot = { version: number; values: Map<string, string> };
let base: Snapshot | undefined;
let loading: Promise<void> | undefined;
let saving: Promise<void> | undefined;

async function open(): Promise<Snapshot> {
  const saved = await invoke<{ version: number; values: Record<string, unknown> }>('surface:open-layout');
  if (!Number.isSafeInteger(saved?.version) || saved.version < 0 || !saved.values ||
      Array.isArray(saved.values) || typeof saved.values !== 'object') throw new Error('Invalid Lambda desktop');
  const entries = new Map<string, string>();
  for (const [key, value] of Object.entries(saved.values)) {
    if (belongs(key) && typeof value === 'string') entries.set(key, value);
  }
  return { version: saved.version, values: entries };
}

function adopt(snapshot: Snapshot) {
  base = snapshot;
  values.clear();
  for (const [key, value] of snapshot.values) values.set(key, value);
}

export async function restoreLayout() {
  if (base) return;
  loading ??= open().then(adopt).finally(() => { loading = undefined; });
  await loading;
}

function changes(previous: Map<string, string>, next: Map<string, string>) {
  return [...new Set([...previous.keys(), ...next.keys()])].filter(key => previous.get(key) !== next.get(key));
}

// A reloaded or secondary window may have saved since we opened. Carry
// independent preference changes forward, including deletes. The arrangement
// library is one atomic item, so two different edits to it require a reload.
function reconcile(previous: Snapshot, latest: Snapshot) {
  const merged = new Map(latest.values);
  for (const key of changes(previous.values, values)) {
    const next = values.get(key);
    const other = latest.values.get(key);
    if (other !== previous.values.get(key) && other !== next) {
      throw new Error('This arrangement changed in another window. Reload to use the saved desktop.');
    }
    if (next === undefined) merged.delete(key);
    else merged.set(key, next);
  }
  adopt(latest);
  for (const key of changes(latest.values, merged)) {
    const value = merged.get(key);
    if (value === undefined) values.delete(key);
    else values.set(key, value);
  }
}

async function drain() {
  let conflicts = 0;
  while (base && changes(base.values, values).length) {
    const previous: Snapshot = base;
    const submitted = new Map(values);
    const version = await invoke<number | null>('surface:commit-layout', Object.fromEntries(submitted), previous.version);
    if (version === null) {
      if (++conflicts > 3) throw new Error('The desktop is busy in another window. Try again.');
      reconcile(previous, await open());
      continue;
    }
    if (!Number.isSafeInteger(version) || version <= previous.version) throw new Error('Invalid desktop save receipt.');
    // Preserve edits made during the request for the next iteration.
    base = { version, values: submitted };
    conflicts = 0;
  }
}

export function flushLayout(): Promise<void> {
  if (!saving && base && changes(base.values, values).length) {
    saving = drain().finally(() => { saving = undefined; });
  }
  return saving ?? Promise.resolve();
}

function changed() {
  if (!base || saving) return;
  void flushLayout().catch(error => {
    showToast({ key: 'lambda-layout-save', tone: 'danger', title: 'Could not save the desktop',
      body: error instanceof Error ? error.message : 'Try again after checking the profile.' });
  });
}

export const layoutStorage = {
  getItem(key: string) { return values.get(key) ?? null; },
  setItem(key: string, value: string) {
    if (!belongs(key) || values.get(key) === value) return;
    values.set(key, value);
    changed();
  },
  removeItem(key: string) {
    if (values.delete(key)) changed();
  },
};
