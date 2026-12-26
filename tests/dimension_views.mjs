#!/usr/bin/env node
// Run with node tests/dimension_views.mjs. Exercise the production ?raw import
// and the same package registry, lattice validator and search as Launcher.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
const server = await createServer({
  root, configFile: false, logLevel: 'error',
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
});

try {
  const { installShipped } = await server.ssrLoadModule('/lambda/ui/installed.ts');
  const { dimensionPackage, chatPorts } = await server.ssrLoadModule('/lambda/ui/dimension.ts');
  const { liveBonds, publish, route, onTheWires, watchFlow } = await server.ssrLoadModule('/lambda/ui/flow.ts');
  const lookup = kind => ({ports: chatPorts[kind.split('.').at(-1)]});
  const { allAtoms, validateLattice } = await server.ssrLoadModule('/lambda/core/lattice.ts');
  const { packages, packageOf, defaultView, search } = await server.ssrLoadModule('/lambda/core/packages.ts');
  const { deskLattice } = await server.ssrLoadModule('/lambda/core/presets.ts');
  installShipped();
  installShipped();
  assert.deepEqual(packages().map(({ id }) => id), ['lambda', 'antimatter']);
  const kit = packageOf('antimatter');
  assert.equal(kit.title, 'Antimatter Next');
  assert.equal(defaultView(kit).id, 'antimatter.desk');
  assert.deepEqual(defaultView(kit).build(), deskLattice());
  assert.deepEqual(kit.views.map(({ id }) => id), [
    'antimatter.desk', 'antimatter.chat', 'antimatter.panes', 'co.antimatter.next.chat', 'co.antimatter.next.focus',
  ]);
  assert.equal(kit.views.filter(view => view.default).length, 1);
  assert.equal(kit.blocks.filter(block => block.atom === 'lambda.chat.composer').length, 1);
  assert(!kit.blocks.some(block => block.id === 'settings'));

  for (const [title, expected] of [['Chat', ['transcript', 'composer']], ['Focus', ['transcript']]]) {
    const { views } = search(title).find(({ pack }) => pack.id === 'antimatter');
    const view = views.find(entry => entry.title === title);
    assert(view?.tags?.length);
    const lattice = view.build();
    assert.deepEqual(validateLattice(lattice), []);
    assert.equal(liveBonds(lattice, lookup).length, title === 'Chat' ? 1 : 0);
    assert.deepEqual(allAtoms(lattice).map(entry => entry.atom), expected.map(id => 'lambda.chat.' + id));
    assert.deepEqual(lattice.stage.molecules, [lattice.root.placements[0].molecule.id]);
    assert.equal(lattice.root.placements[0].molecule.layout.arrangement, 'stack');
    allAtoms(lattice)[0].props.changed = true;
    assert.deepEqual(allAtoms(view.build())[0].props, {});
  }

  const desk = deskLattice();
  const [choose, prefill] = desk.bonds;
  const invalid = [
    { ...choose, id: 'other' }, { ...prefill, id: 'reversed', from: prefill.to, to: prefill.from },
    { ...choose, id: 'mismatched', to: prefill.to },
    { ...prefill, id: 'unknown', from: {atom: 'not-present', port: 'reply'} },
    { ...prefill, id: 'cycle', from: {atom: 'd-composer-a', port: 'sent'} },
  ];
  assert.deepEqual(liveBonds({...desk, bonds: [...desk.bonds, ...invalid]}, lookup), desk.bonds);
  const pulses = [];
  const stop = watchFlow(event => pulses.push(event));
  route(desk.bonds, 'desk', 'one');
  const answer = thread => publish(prefill.from.atom, 'reply', 'private answer', thread);
  answer('two');
  assert.equal(pulses.length, 0);
  answer('one');
  assert.equal(pulses.length, 1);
  assert.equal(pulses[0].value, 'Private chat');
  assert.equal(onTheWires().length, 1);
  assert.equal(JSON.stringify(onTheWires()).includes('private answer'), false);
  route([choose], 'desk', 'one');
  route(desk.bonds, 'desk', 'one');
  assert.deepEqual(onTheWires(), []);
  answer('one');
  route(desk.bonds, 'desk', 'two');
  assert.deepEqual(onTheWires(), []);
  answer('two');
  route(desk.bonds, 'other', 'two');
  assert.deepEqual(onTheWires(), []);
  stop();

  const manifest = await readFile(new URL('../lambda/dimension/antimatter.nildata', import.meta.url), 'utf8');
  for (const [before, after] of [
    ['"co.antimatter.next"', '"other.kit"'],
    ['"co.antimatter.next.transcript"', '"lambda.matrix"'],
    ['id is "reply"', 'id is "bogus"'],
    ['id is "sent"', 'id is "prefill"'],
    ['direction is "out"', 'direction is "in"'],
    ['item is "conversation"', 'item is "text"'],
    ['item is "co.antimatter.next.composer"', 'item is "co.antimatter.next.settings"'],
    ['id is "focus"', 'id is "chat"'],
    ['default is true', 'default is false'],
    ['arrangement is "stack"', 'arrangement is "grid"'],
  ]) {
    assert(manifest.includes(before), before);
    assert.throws(() => dimensionPackage(kit, manifest.replace(before, after)), Error);
    assert.equal(packageOf('antimatter'), kit);
  }
  console.log('Dimension Desk, Chat, Focus, Launcher discovery and invalid view rejection passed.');
} finally {
  await server.close();
}
