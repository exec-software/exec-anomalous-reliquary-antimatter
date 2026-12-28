// Run with node tests/assistant_setup.mjs [path to Chrome or Chromium].
// The real wizard and settings panel share a disposable in-memory setup service.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
const room = mkdtempSync(join(tmpdir(), 'am-setup-'));
try {
  buildSync({
    stdin: {
      resolveDir: fileURLToPath(new URL('..', import.meta.url)), loader: 'jsx',
      contents: `
        import { createRoot } from 'react-dom/client';
        import { AssistantPanel } from './renderer/src/components/settings/AssistantPanel';
        import { SetupWizard } from './renderer/src/components/setup/SetupWizard';
        import { AtomaDock } from './renderer/src/components/universes/AtomaDock';
        import { Avatar } from './renderer/src/environment/avatar/Avatar';
        import { SYSTEM_PROMPT } from './renderer/src/environment/avatar/persona';
        import { DEFAULT_ASSISTANT, LEGACY_ASSISTANT, renderAssistantIdentity } from './src/api/setup';

        const check = (condition, message) => { if (!condition) throw Error(message); };
        const root = createRoot(document.querySelector('main'));
        const field = () => document.querySelector('input[placeholder="Atoma"]');
        const label = name => document.querySelector('[aria-label="' + name + '"]');
        const style = () => document.querySelector('textarea');
        const button = name => [...document.querySelectorAll('button')].find(b => b.textContent === name);
        async function until(test) {
          for (let i = 0; i < 80; i++) {
            if (test()) return;
            await new Promise(resolve => setTimeout(resolve, 10));
          }
          throw Error('Timed out waiting for ' + test);
        }

        async function verify() {
          check(DEFAULT_ASSISTANT.name === 'Atoma' && DEFAULT_ASSISTANT.personality.includes('engineering colleague'), 'Default style');
          const identity = renderAssistantIdentity(DEFAULT_ASSISTANT);
          check(identity.includes('Use this default working style.') && identity.includes(DEFAULT_ASSISTANT.personality), 'Default introduction');
          check(renderAssistantIdentity(LEGACY_ASSISTANT) === '', 'Legacy prompt');
          check(renderAssistantIdentity({name:'Atoma', personality:''}).startsWith('Your name is "Atoma".'), 'Cleared style');
          const custom = {name:'Nova', personality:'Be concise.'};
          check(renderAssistantIdentity(custom).includes('The user has chosen this personality'), 'Custom introduction');

          let assistant;
          const writes = [];
          window.electronAPI = {
            onStreamData() {}, onToolActivity() {}, onToolApproval() {},
            user: { get: async () => ({name:'', pronouns:'', about:'', updatedAt:0}) },
            setup: {
              get: async () => ({assistant}),
              onChanged: () => () => {},
              updateAssistant: async patch => {
                writes.push(patch);
                assistant = {...assistant, ...patch};
                return {assistant};
              },
            },
          };
          for (const initial of [DEFAULT_ASSISTANT, LEGACY_ASSISTANT, custom]) {
            assistant = {...initial};
            root.render(<SetupWizard key={initial.name} />);
            await until(() => button('Save and continue')?.disabled === false);
            button('Save and continue').click();
            await until(() => document.querySelector('#setup-title')?.textContent === 'Your assistant');
            check(document.querySelector('[role="dialog"] input[placeholder="Atoma"]')?.value === initial.name &&
              style().value === initial.personality, 'Wizard ' + initial.name);
            let visits = 0;
            root.render(<AssistantPanel onOpenRemoteSettings={() => { visits++; }} />);
            await until(() => button('Save assistant') && field()?.disabled === false);
            button('Open Remote settings').click();
            check(visits === 1 && document.querySelector('#atoma-host-title')?.innerText === 'Atoma Host', 'Remote shortcut');
            check(field().value === initial.name && style().value === initial.personality, 'Settings ' + initial.name);
          }
          check(writes.length === 0, 'Viewing an existing assistant must not overwrite it');
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(style(), '');
          style().dispatchEvent(new Event('input', {bubbles:true}));
          await until(() => !button('Save assistant').disabled);
          button('Save assistant').click();
          await until(() => document.querySelector('[role=status]'));
          check(JSON.stringify(writes) === '[{"personality":""}]', 'Save only the cleared style');
          check(assistant.name === 'Nova' && assistant.personality === '', 'Preserve custom name');

          const showTools = name => root.render(<>
            <AtomaDock assistantName={name} threadTitle="Current chat" messages={[]} streaming={false} />
            <Avatar assistantName={name} source={{model:'fixture'}} />
          </>);
          showTools(assistant.name);
          await until(() => label('Nova for this workbench') && label('Open Nova in the editor'));
          const dock = label('Nova for this workbench');
          check(dock.querySelector('[title="Nova"]') && dock.querySelector('[title="Current chat"]') &&
            dock.innerText.includes('Ask Nova') && label('Resize Nova panel'), 'Workbench title, thread and labels');
          dock.querySelector('button[title="Minimise"]').click();
          await until(() => label('Show Nova'));
          const orb = label('Open Nova in the editor');
          check(orb.title.startsWith('Nova — ') && orb.getAttribute('aria-expanded') === 'false', 'Editor orb');
          orb.click();
          await until(() => label('Ask Nova about this file'));
          check(label('Nova in the editor').innerText.includes('Nova online.') &&
            label('Close Nova in the editor').getAttribute('aria-expanded') === 'true', 'Editor greeting');
          check(!SYSTEM_PROMPT.includes('Cherenkov') && !SYSTEM_PROMPT.includes('Atoma'), 'Host supplies editor identity');
          showTools(LEGACY_ASSISTANT.name);
          await until(() => label('Show Antimatter') && label('Ask Antimatter about this file'));
          label('Show Antimatter').click();
          await until(() => label('Antimatter for this workbench'));
          check(!document.querySelector('main').innerText.includes('Nova'), 'Name updated in open and minimised panels');
        }
        verify().then(() => document.body.textContent = 'passed').catch(e => document.body.textContent = e.message);
      `,
    },
    jsx: 'automatic', define: { 'process.env.NODE_ENV': '"production"' }, bundle: true,
    outfile: join(room, 'setup.js'),
  });
  const page = join(room, 'setup.html');
  writeFileSync(page, '<!doctype html><meta charset=utf-8><main></main><script src="setup.js"></script>');
  const html = execFileSync(process.argv[2] || 'google-chrome', [
    '--headless', '--disable-gpu', '--no-first-run', '--disable-background-networking',
    '--user-data-dir=' + join(room, 'profile'), '--virtual-time-budget=5000', '--dump-dom', pathToFileURL(page).href,
  ], { encoding: 'utf8', timeout: 30000, stdio: 'pipe' });
  assert.match(html, /<body>passed<\/body>/);
  console.log('Assistant setup, saved profiles, prompt wording, workbench and editor identity passed.');
} finally {
  rmSync(room, { recursive: true, force: true });
}
