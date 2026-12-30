import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

// Use the renderer's actual restore filter and its TypeScript dependencies.
const require = createRequire(import.meta.url);
require.extensions['.ts'] = (module, filename) => {
  const { outputText } = ts.transpileModule(readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  module._compile(outputText, filename);
};
const { restorable } = require('../renderer/src/lib/pins.ts');
const { UNTITLED_THREAD_TITLE } = require('../renderer/src/lib/conversation.ts');

function empty(id, title = UNTITLED_THREAD_TITLE) {
  return { id, title, messages: [], createdAt: 1, revision: 1 };
}

const selected = empty('second', 'Second notebook');
const populated = { ...empty('first'), messages: [{ id: 'note', role: 'user', content: 'Keep this note' }] };
const held = { first: { text: 'Unsent', attachments: [] } };
const bookmark = { id: 'bookmark', threadId: 'first', messageId: 'note' };

// The initial automatic save must keep both identities in their stored order.
for (const threads of [[selected, populated], [populated, selected]]) {
  const restored = restorable(threads, held, [bookmark], selected.id);
  assert.deepEqual(restored, { threads, pinned: [bookmark] });
  assert.equal(restored.threads.find((row) => row.id === selected.id), selected);
}
const blank = empty('chosen');
assert.deepEqual(restorable([blank], {}, [], blank.id).threads, [blank]);

// Inactive empty placeholders can still be removed. Preserve meaningful
// content, including a draft with a file and no text.
const attached = empty('file');
const typed = empty('typed');
const pinned = { ...empty('pinned'), pinnedAt: 5 };
const bound = { ...empty('bound'), workspaceBinding: { confirmed: true } };
const drafts = {
  file: { text: '', attachments: [{ name: 'note.txt', size: 1 }] },
  typed: { text: 'Pending' },
  chosen: { text: '', attachments: [] },
};
const rows = [blank, populated, selected, attached, typed, pinned, bound];
for (const active of [null, 'missing', populated.id]) {
  assert.deepEqual(restorable(rows, drafts, [bookmark, { threadId: 'chosen' }], active), {
    threads: [populated, attached, typed, pinned, bound], pinned: [bookmark],
  });
}
assert.deepEqual(restorable([], {}, [], 'missing'), { threads: [], pinned: [] });
console.log('Selected empty chats, saved order, draft attachments and inactive cleanup passed.');
