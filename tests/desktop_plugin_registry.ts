import assert from 'node:assert/strict';
import test from 'node:test';
import {
  findToolWindow,
  getPluginRegistry,
  listPlugins,
  registerPlugin,
  runPluginAction,
  subscribePluginRegistry,
  toolWindowsAt,
} from '../renderer/src/plugins/registry.ts';
import type { AntimatterPlugin, PluginActionContext, ToolWindowDef } from '../renderer/src/plugins/types.ts';

const emptyPanel = () => null;

function plugin(id: string, contributions: Partial<AntimatterPlugin> = {}): AntimatterPlugin {
  return { id, name: id, version: '1.0.0', description: 'Test plugin', ...contributions };
}

test('contributions have a stable snapshot and shared menus merge in order', () => {
  registerPlugin(plugin('ordered-z', {
    actions: [{ id: 'ordered.action-z', title: 'Last', run() {} }],
    menus: [
      { id: 'ordered.shared', title: 'Shared', actions: ['ordered.action-z', 'ordered.action-a'] },
      { id: 'ordered.first', title: 'First', order: -1, actions: ['ordered.action-z'] },
    ],
    toolbars: [{ id: 'ordered.toolbar-z', title: 'Last toolbar', location: 'chat', actions: ['ordered.action-z'] }],
    settings: [{ id: 'ordered.settings-z', title: 'Last settings', render: emptyPanel }],
  }));
  registerPlugin(plugin('ordered-a', {
    actions: [{ id: 'ordered.action-a', title: 'First', run() {} }],
    menus: [{ id: 'ordered.shared', title: 'Shared', actions: ['ordered.action-a'] }],
    toolbars: [{ id: 'ordered.toolbar-a', title: 'First toolbar', location: 'chat', render: emptyPanel }],
    settings: [{ id: 'ordered.settings-a', title: 'First settings', order: -1, render: emptyPanel }],
  }));

  const registry = getPluginRegistry();
  assert.equal(registry, getPluginRegistry());
  assert.deepEqual(registry.menus.map((menu) => menu.id), ['ordered.first', 'ordered.shared']);
  assert.deepEqual(registry.menus[1]?.actions, ['ordered.action-a', 'ordered.action-z']);
  assert.deepEqual(registry.toolbars.map((toolbar) => toolbar.id), ['ordered.toolbar-a', 'ordered.toolbar-z']);
  assert.deepEqual(registry.settings.map((section) => section.id), ['ordered.settings-a', 'ordered.settings-z']);
});

test('a duplicate contribution ID rejects the entire registration', () => {
  const window: ToolWindowDef = { id: 'unique.window', title: 'Window', anchor: 'bottom', icon: emptyPanel, render: emptyPanel };
  const contributions: Partial<AntimatterPlugin> = {
    actions: [{ id: 'unique.action', title: 'Action', run() {} }],
    toolbars: [{ id: 'unique.toolbar', title: 'Toolbar', location: 'workspace', render: emptyPanel }],
    settings: [{ id: 'unique.settings', title: 'Settings', render: emptyPanel }],
    toolWindows: [window],
  };
  registerPlugin(plugin('unique-owner', contributions));
  const registry = getPluginRegistry();
  let notifications = 0;
  const unsubscribe = subscribePluginRegistry(() => { notifications += 1; });
  try {
    for (const [key, entries] of Object.entries(contributions)) {
      assert.throws(() => registerPlugin(plugin('unique-collision', { [key]: entries })), /Duplicate plugin .* ID "unique\..*".*unique-owner/);
    }
    assert.equal(getPluginRegistry(), registry);
    assert.equal(notifications, 0);
    assert.equal(findToolWindow(window.id), window);
  } finally {
    unsubscribe();
  }
});

test('re-registering a plugin replaces old contributions and notifies active subscribers', () => {
  const id = 'replace-plugin';
  const window: ToolWindowDef = { id: 'replace.window', title: 'Window', anchor: 'right', icon: emptyPanel, render: emptyPanel };
  const original = plugin(id, {
    toolWindows: [window],
    actions: [{ id: 'replace.action', title: 'Original action', run() {} }],
    menus: [{ id: 'replace.menu', title: 'Menu', actions: ['replace.action'] }],
  });
  const replacement = plugin(id, { actions: [{ id: 'replace.action', title: 'Replacement action', run() {} }] });
  const snapshots: ReturnType<typeof getPluginRegistry>[] = [];
  const unsubscribe = subscribePluginRegistry(() => { snapshots.push(getPluginRegistry()); });
  try {
    assert.equal(registerPlugin(original), original);
    assert.ok(toolWindowsAt('right').includes(window));
    registerPlugin(replacement);
    assert.equal(findToolWindow(window.id), undefined);
    assert.deepEqual(listPlugins().filter((entry) => entry.id === id), [replacement]);
    assert.equal(snapshots.length, 2);
    assert.equal(snapshots[1], getPluginRegistry());
    assert.ok(snapshots[0]?.menus.some((menu) => menu.id === 'replace.menu'));
    assert.ok(!snapshots[1].menus.some((menu) => menu.id === 'replace.menu'));
    assert.equal(snapshots[1].actions.find((action) => action.id === 'replace.action')?.title, 'Replacement action');
  } finally {
    unsubscribe();
  }
  registerPlugin(plugin(id));
  assert.equal(snapshots.length, 2);
});

test('dispatch evaluates scope against the current page and workspace', async () => {
  const context: PluginActionContext = {
    page: 'chat',
    shell: {
      workspace: null, conversation: null, sources: { providers: [], activeProviderId: '', activeModelId: '' },
      selectProvider() {}, openPage() {}, openModelLibrary() {},
    },
    openToolWindow() {},
    openPluginSettings() {},
  };
  const destinations: string[] = [];
  registerPlugin(plugin('scoped-plugin', {
    actions: [
      {
        id: 'scoped.action', title: 'Workspace action',
        visible: ({ page }) => page === 'environment',
        enabled: ({ shell }) => !!shell.workspace && shell.workspaceReady === true,
        async run({ shell }) { destinations.push(shell.workspace!); },
      },
      {
        id: 'scoped.failing', title: 'Unavailable context',
        visible() { throw new Error('Missing context.'); },
        run() { throw new Error('Unavailable contributions cannot run.'); },
      },
    ],
  }));
  assert.equal(await runPluginAction('scoped.action', context), false);
  const editor = { ...context, page: 'environment' as const };
  assert.equal(await runPluginAction('scoped.action', editor), false);
  assert.equal(await runPluginAction('scoped.failing', editor), false);
  const ready = { ...editor, shell: { ...editor.shell, workspace: '/fixture', workspaceReady: true } };
  assert.equal(await runPluginAction('scoped.action', ready), true);
  assert.deepEqual(destinations, ['/fixture']);
});
