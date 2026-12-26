/** Translate the bundled Dimension declaration into the existing Antimatter kit.
 * The host owns the implementations. A module id can select only one of these
 * three cards. There is no program, verb or resource loader on this path.
 */
import { nilBoolean, nilItems, nilMember, nilText, nilTextArray, parseNilData, type NilValue } from '../../src/api/nildata';
import { LATTICE_VERSION, type Lattice, type Molecule } from '../core/lattice';
import type { Block, Package, ShippedView } from '../core/packages';
import type { Port } from '../core/wiring';

// The same port definitions control both the wiring editor and what the host accepts.
export const chatPorts = {
  conversations: [{ id: 'chosen', title: 'Chosen', direction: 'out', carries: ['conversation'] }],
  transcript: [
    { id: 'conversation', title: 'Showing', direction: 'in', carries: ['conversation'] },
    { id: 'reply', title: 'Reply', direction: 'out', carries: ['text'] },
  ],
  composer: [
    { id: 'prefill', title: 'Prefill', direction: 'in', carries: ['text'] },
    { id: 'sent', title: 'Sent', direction: 'out', carries: ['text'] },
  ],
} as const satisfies Record<string, readonly Port[]>;

type Card = Block & { atom: string };
const application = 'co.antimatter.next';
const surfaces = new Map([
  [`${application}.conversations`, 'lambda.chat.conversations'],
  [`${application}.transcript`, 'lambda.chat.transcript'],
  [`${application}.composer`, 'lambda.chat.composer'],
]);
const text = (row: NilValue, key: string) => nilText(nilMember(row, key), key);

function verifyPorts(item: NilValue, name: string) {
  const expected: readonly Port[] = chatPorts[name as keyof typeof chatPorts];
  const remaining = new Map(expected.map(port => [port.id, port]));
  for (const port of nilItems(nilMember(item, 'ports'), 'ports')) {
    const id = text(port, 'id');
    const match = remaining.get(id);
    const types = nilTextArray(nilMember(port, 'accepts'), 'accepts');
    if (!match || match.direction !== text(port, 'direction') || types.length !== match.carries.length ||
        types.some((type, index) => type !== match.carries[index])) throw new Error(`Unsupported port ${name}.${id}`);
    remaining.delete(id);
  }
  if (remaining.size) throw new Error(`Incomplete ports for ${name}`);
}

// A staged layout leaves a free desktop underneath for other cards and
// supports Escape just like the existing assembled Antimatter view.
function stack(id: string, title: string, blocks: readonly Card[]): Lattice {
  const cards: Molecule[] = blocks.map(({ id: key, atom, title }) => ({
    id: `${id}-${key}`, title, atoms: [{ id: `${id}-${key}-atom`, atom, props: {} }],
  }));
  const frame = `${id}-frame`;
  return {
    version: LATTICE_VERSION, id, name: title, revision: 0,
    root: {
      kind: 'field', id: `${id}-desktop`,
      placements: [{
        x: 0.08, y: 0.07, width: 0.84, height: 0.84, z: 1,
        molecule: {
          id: frame, title,
          layout: { kind: 'tile', id: `${id}-stack`, arrangement: 'stack', contents: cards },
        },
      }],
    },
    stage: { mode: 'single', molecules: [frame] },
    ...(blocks.some(block => block.id === 'composer') ? {
      bonds: [{
        id: `${id}-draft`, from: { atom: `${id}-transcript-atom`, port: 'reply' },
        to: { atom: `${id}-composer-atom`, port: 'prefill' },
      }],
    } : {}),
  };
}

export function dimensionPackage(kit: Package, source: string): Package {
  const app = parseNilData(source);
  if (text(app, 'schema') !== 'anomalous.application.preview1' || text(app, 'id') !== application) {
    throw new Error('Unexpected Dimension application');
  }
  const cards = new Map<string, Card>();
  for (const item of nilItems(nilMember(app, 'modules'), 'modules')) {
    const id = text(item, 'id');
    // The headless settings module is managed by the desktop preferences bridge.
    if (id === `${application}.settings` && !nilMember(item, 'kind')) continue;
    const atom = surfaces.get(id);
    const block = atom && kit.blocks.find(entry => entry.atom === atom);
    const discovery = nilMember(item, 'discovery');
    if (!atom || !block || !discovery || text(item, 'kind') !== 'card' || cards.has(id)) {
      throw new Error(`Unsupported Dimension card ${id}`);
    }
    verifyPorts(item, block.id);
    cards.set(id, { ...block, atom, title: text(discovery, 'title'), does: text(discovery, 'description') });
  }

  const views = new Map<string, ShippedView>();
  for (const item of nilItems(nilMember(app, 'views'), 'views')) {
    const key = text(item, 'id');
    const layout = nilMember(item, 'lattice');
    const primary = nilBoolean(nilMember(item, 'default'), 'default', false);
    if (!layout || views.has(key) || primary !== (key === 'desk')) throw new Error(`Invalid Dimension view ${key}`);
    const arrangement = text(layout, 'arrangement');
    const blocks = nilTextArray(nilMember(layout, 'modules'), 'modules').map(module => {
      const card = cards.get(module);
      if (!card) throw new Error(`Missing Dimension card ${module}`);
      return card;
    });
    // Retain the richer free desk and its existing bonds, toolbar and
    // saved-layout id. The legacy assembled view already owns antimatter.chat.
    const shape = blocks.map(block => block.id).join(' ');
    if (key === 'desk' && arrangement === 'columns' && shape === 'conversations transcript composer') {
      const desk = kit.views.find(view => view.id === 'antimatter.desk' && view.default);
      if (!desk) throw new Error('Missing default Antimatter desk');
      views.set(key, desk);
      continue;
    }
    if (arrangement !== 'stack' || !((key === 'chat' && shape === 'transcript composer')
      || (key === 'focus' && shape === 'transcript'))) throw new Error(`Unsupported Dimension view ${key}`);
    const id = `${application}.${key}`;
    const title = text(item, 'title');
    const tags = nilTextArray(nilMember(item, 'tags'), 'tags');
    views.set(key, {
      id, title, says: text(item, 'description'), tags: tags.length ? tags : [key === 'chat' ? 'conversation' : 'reading'],
      build: () => stack(id, title, blocks),
    });
  }
  const chat = views.get('chat');
  const focus = views.get('focus');
  if (!views.has('desk') || !chat || !focus) throw new Error('Incomplete Dimension views');
  return {
    ...kit, title: text(app, 'title'), by: text(app, 'by'), says: text(app, 'description'),
    version: text(app, 'version').replace(/^v/, ''),
    blocks: kit.blocks.map(block => cards.get(`${application}.${block.id}`) ?? block),
    views: [...kit.views, chat, focus],
  };
}
