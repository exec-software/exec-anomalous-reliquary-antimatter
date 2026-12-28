// Run with node tests/connected_chat_search.mjs [path to Chrome or Chromium].
// Mount the shipped transcript and headers against an in-memory, host-filtered peer list.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const room = mkdtempSync(join(tmpdir(), 'am-connected-'));
try {
  buildSync({
    stdin: {
      resolveDir: fileURLToPath(new URL('..', import.meta.url)), loader: 'jsx',
      contents: `
        import { useState } from 'react';
        import { createRoot } from 'react-dom/client';
        import { LatticeProvider } from './lambda/ui/lattice-state';
        import { Transcript, Status } from './lambda/ui/atoms/chat';
        import { ChatSurfaceProvider } from './renderer/src/chatSurface';
        import { ChatCoordinationPanel } from './renderer/src/components/ChatCoordinationPanel';
        import { ChatHeader } from './renderer/src/components/layout/ChatHeader';
        import Sidebar from './renderer/src/components/Sidebar/Sidebar';
        import { IDLE_STATS } from './renderer/src/lib/liveTurns';

        const root = createRoot(document.querySelector('main'));
        const check = (ok, message) => { if (!ok) throw Error(message); };
        const find = name => document.querySelector('[aria-label="' + name + '"]');
        const rows = () => [...document.querySelectorAll('ul[aria-label="Eligible chats"] li')].map(row => row.querySelector('button').textContent).join(',');
        const toggle = () => document.querySelector('button[aria-label^="Connected chats"]');
        async function until(test) {
          for (let i = 0; i < 80; i++) {
            if (test()) return;
            await new Promise(resolve => setTimeout(resolve, 10));
          }
          throw Error('Timed out waiting for ' + test);
        }
        function change(element, value) {
          const input = element instanceof HTMLInputElement;
          const prototype = input ? HTMLInputElement.prototype : HTMLSelectElement.prototype;
          Object.getOwnPropertyDescriptor(prototype, 'value').set.call(element, value);
          element.dispatchEvent(new Event(input ? 'input' : 'change', { bubbles:true }));
        }
        const peers = [
          { id:'build', title:'Build checks', connected:false, running:false },
          { id:'review', title:'API review', connected:true, running:true },
        ];
        let notify;
        const calls = [];
        const api = {
          onChanged(listener) { notify = listener; return () => { notify = undefined; }; },
          async state(threadId) {
            calls.push('read:' + threadId);
            const main = threadId === 'main';
            return { threadId, workspace:'/fixture', peers:main ? peers.map(peer => ({...peer})) : [{...peers[0], title:'Other peer'}],
              messages: main ? [{id:'note', sourceThreadId:'review', targetThreadId:'main', sourceTitle:'API review',
                status:'queued', body:'Review ready', createdAt:1}] : [] };
          },
          async connect(threadId, id) { calls.push('connect:' + id); peers.find(p => p.id === id).connected = true; },
        };
        function Fixture({lambda}) {
          const [threadId, select] = useState('main');
          const [pending, count] = useState(0);
          const [open, show] = useState(false);
          const coordination = {open, pending, onToggle:() => show(value => !value)};
          const transcript = <ChatCoordinationPanel api={api} threadId={threadId} threadTitle={threadId}
            open={open} workspaceKey="/fixture" beforeLoad={async id => { calls.push('save:' + id); }}
            onPendingChange={(_, n) => count(n)} onClose={() => show(false)} onOpenThread={select} />;
          const header = <ChatHeader stats={IDLE_STATS} sessionStartedAt={Date.now()} viewMode="transcript"
            coordination={lambda ? undefined : coordination} />;
          if (!lambda) return <>{header}{transcript}</>;
          return <ChatSurfaceProvider value={{transcript, coordination, status:header, active:threadId, conversations:[]}}>
            <LatticeProvider><Transcript instance={{id:'fixture'}} /><Status /></LatticeProvider>
          </ChatSurfaceProvider>;
        }
        async function verify() {
          for (const lambda of [true, false]) {
            peers[0].connected = false;
            peers[0].running = false;
            root.render(<Fixture key={String(lambda)} lambda={lambda} />);
            await until(() => find('Connected chats, 1 queued note'));
            check(document.querySelectorAll('button[aria-label^="Connected chats"]').length === 1, 'One toggle per shell');
            check(toggle().getAttribute('aria-expanded') === 'false' && toggle().getAttribute('aria-haspopup') === 'dialog', 'Closed dialog');
            toggle().click();
            await until(() => rows() === 'Build checks,API review');
            check(toggle().getAttribute('aria-expanded') === 'true', 'Open dialog');
            const search = find('Search eligible chats');
            const filter = find('Filter eligible chats by status');
            const initialCalls = calls.length;
            change(search, '  BUILD ');
            await until(() => rows() === 'Build checks');
            change(filter, 'working');
            await until(() => document.body.innerText.includes('No eligible chats match your filters.'));
            change(search, '');
            await until(() => rows() === 'API review');
            change(filter, 'idle');
            await until(() => rows() === 'Build checks');
            change(filter, 'connected');
            await until(() => rows() === 'API review');
            change(filter, 'unconnected');
            await until(() => rows() === 'Build checks');
            check(calls.length === initialCalls, 'Local filters only');
            change(filter, 'working');
            await until(() => rows() === 'API review');
            peers[0].running = true;
            notify({threadIds:['build']});
            await until(() => rows() === 'Build checks,API review');
            find('Connect Build checks').click();
            await until(() => find('Disconnect Build checks'));
            check(calls.slice(-3).join(',') === 'save:main,connect:build,read:main', 'Checkpoint before connect');
            change(search, 'build');
            await until(() => rows() === 'Build checks');
            document.querySelector('[title="Open Build checks"]').click();
            await until(() => rows() === 'Other peer');
            check(find('Search eligible chats').value === '' && find('Filter eligible chats by status').value === 'all', 'Reset on chat switch');
            check(toggle().getAttribute('aria-label') === 'Connected chats' && !document.body.innerText.includes('Review ready'), 'Scoped mailbox');
            find('Close connected chats').click();
            await until(() => !document.querySelector('[role="dialog"]'));
          }
          const threads = [{id:'main', title:'Main', projectId:'p', messages:[{role:'assistant', content:'Ready'}]}];
          root.render(<Sidebar threads={threads} assistantName="Nova" activeProjectId="p" search="" projects={[]} pinned={[]} drafts={{}} working={new Set()} />);
          await until(() => document.body.innerText.includes('Nova: Ready'));
        }
        verify().then(() => document.body.textContent = 'passed').catch(e => document.body.textContent = e.message);
      `,
    },
    jsx: 'automatic', define: { 'process.env.NODE_ENV': '"production"' }, bundle: true,
    outfile: join(room, 'search.js'),
  });
  const page = join(room, 'search.html');
  writeFileSync(page, '<!doctype html><meta charset=utf-8><main></main><script>window.onerror = message => document.body.textContent = message</script><script src="search.js"></script>');
  const html = execFileSync(process.argv[2] || 'google-chrome', [
    '--headless', '--disable-gpu', '--no-first-run', '--disable-background-networking',
    '--user-data-dir=' + join(room, 'profile'), '--virtual-time-budget=5000', '--dump-dom', pathToFileURL(page).href,
  ], { encoding: 'utf8', timeout: 30000, stdio: 'pipe' });
  assert.match(html, /<body>passed<\/body>/);
  console.log('Connected chat controls, peer search and filters, scoped notes, and sidebar identity passed.');
} finally {
  rmSync(room, { recursive: true, force: true });
}
