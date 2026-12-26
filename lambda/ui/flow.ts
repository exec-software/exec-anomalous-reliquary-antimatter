/** One live desktop per renderer. Only connected, compatible ports carry values.
 * Chat events are scoped to the conversation that produced them. They never
 * replay into a new connection or enter the layout, instruments or relay.
 */
import { useCallback, useLayoutEffect, useSyncExternalStore } from 'react';
import { allAtoms, type Lattice } from '../core/lattice';
import { compatible, wouldCycle, type Bond, type Endpoint, type Port } from '../core/wiring';

type Lookup = (kind: string) => { ports?: readonly Port[] } | undefined;
export type Signal = { value: unknown; thread?: string };
type Delivery = Signal & { source?: Bond };
const key = (end: Endpoint) => `${end.atom}:${end.port}`;
const held = new Map<string, Delivery>();
const listeners = new Map<string, Set<() => void>>();
let wires: readonly Bond[] = [];
let activeView = '';
let activeThread: string | undefined;

// A restored layout has not necessarily passed through the wiring editor.
export function liveBonds(lattice: Lattice, lookup: Lookup): Bond[] {
  const valid: Bond[] = [];
  if (!Array.isArray(lattice.bonds) || !lattice.bonds.length) return valid;
  const ports = new Map(allAtoms(lattice).map(atom => [atom.id, lookup(atom.atom)?.ports]));
  const port = (end: Endpoint) => ports.get(end.atom)?.find(p => p.id === end.port);
  for (const bond of lattice.bonds) {
    if (!bond?.from || !bond.to || !bond.id || valid.some(b => b.id === bond.id)) continue;
    if (!compatible(port(bond.from), port(bond.to), valid, bond.to).compatible ||
        wouldCycle(valid, bond.from, bond.to)) continue;
    valid.push(bond);
  }
  return valid;
}

function update(at: string, next?: Delivery) {
  if (next) held.set(at, next);
  else if (!held.delete(at)) return;
  listeners.get(at)?.forEach(notify => notify());
}

const same = (a: Bond, b: Bond) =>
  a.id === b.id && key(a.from) === key(b.from) && key(a.to) === key(b.to);

export function route(bonds: readonly Bond[], view: string, thread?: string) {
  const previous = wires;
  wires = bonds;
  const replaced = view !== activeView;
  activeView = view;
  activeThread = thread;
  for (const [at, delivery] of held) {
    const source = delivery.source;
    if (replaced || (delivery.thread && delivery.thread !== thread) ||
        (source && !bonds.some(b => same(b, source)))) update(at);
  }
  // Existing display data (e.g. a clock or a note) is useful on a new wire.
  // A message is a live event. Never replay it to a newly attached consumer.
  for (const bond of bonds) {
    if (previous.some(b => same(b, bond))) continue;
    const signal = held.get(key(bond.from));
    if (signal && !signal.thread) update(key(bond.to), { ...signal, source: bond });
  }
}

export function useWires(lattice: Lattice, view: string, thread: string | undefined, lookup: Lookup) {
  useLayoutEffect(() => {
    route(liveBonds(lattice, lookup), view, thread);
  }, [lattice, view, thread, lookup]);
  useLayoutEffect(() => () => route([], ''), []);
}

export type Movement = { bond: string; value: unknown; at: number };
const watchers = new Set<(movement: Movement) => void>();

export function watchFlow(watcher: (movement: Movement) => void): () => void {
  watchers.add(watcher);
  return () => { watchers.delete(watcher); };
}

const display = (signal: Signal) => signal.thread ? 'Private chat' : signal.value;

export function publish(atom: string, port: string, value: unknown, thread?: string): void {
  if (thread && thread !== activeThread) return;
  const signal = { value, thread };
  const from = key({ atom, port });
  // Only stateful sources are held for possible future connections.
  update(from, thread ? undefined : signal);
  for (const bond of wires) {
    if (bond.from.atom !== atom || bond.from.port !== port) continue;
    update(key(bond.to), { ...signal, source: bond });
    for (const watcher of watchers) watcher({ bond: bond.id, value: display(signal), at: Date.now() });
  }
}

export function useSignal(atom: string, port: string): Signal | undefined {
  const at = key({ atom, port });
  const listen = useCallback((notify: () => void) => {
    let set = listeners.get(at);
    if (!set) listeners.set(at, set = new Set());
    set.add(notify);
    return () => {
      set.delete(notify);
      if (!set.size) listeners.delete(at);
    };
  }, [at]);
  return useSyncExternalStore(listen, () => held.get(at), () => undefined);
}

export function useInput<T = unknown>(atom: string, port: string): T | undefined {
  return useSignal(atom, port)?.value as T | undefined;
}

export const onTheWires = (): ReadonlyArray<{ at: string; value: unknown }> =>
  [...held.entries()].map(([at, signal]) => ({ at, value: display(signal) }));
