// Render SetupGate with the packaged host's report and exercise both choices.
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';

const require = createRequire(import.meta.url);
const { buildSync } = createRequire(require.resolve('vite/package.json'))('esbuild');
buildSync({
  stdin: {
    resolveDir: fileURLToPath(new URL('..', import.meta.url)),
    loader: 'jsx',
    contents: `
      import { createRoot } from 'react-dom/client';
      import { flushSync } from 'react-dom';
      import { SetupGate } from './renderer/src/plugins/modelStudio/SetupGate';
      import { idleProgress, planStack, formatBytes } from './src/api/modelStack';

      const report = ${JSON.stringify(JSON.parse(readFileSync(0, 'utf8')))};
      const root = createRoot(document.querySelector('main'));
      flushSync(() => root.render(<SetupGate report={report} progress={idleProgress()} />));
      const [texture, consent] = document.querySelectorAll('input[type=checkbox]');
      const click = node => flushSync(() => node.click());
      function check(includeTextures) {
        const plan = planStack(report, { includeTextures });
        const text = document.querySelector('main').textContent;
        const totals = formatBytes(plan.downloadBytes) + ' / ' + formatBytes(plan.diskBytes);
        if (!text.includes(totals) || !text.includes('Install (' + formatBytes(plan.downloadBytes) + ')'))
          throw Error('Incorrect totals for ' + includeTextures);
        if (text.includes('Hunyuan3D-Paint 2.1') !== includeTextures ||
            text.includes('Tencent Hunyuan Community License') !== includeTextures ||
            document.querySelectorAll('a').length !== plan.licences.length)
          throw Error('Incorrect components or terms');
        if (texture.checked !== includeTextures || consent.checked)
          throw Error('A previous choice carried over');
        click(consent);
        const install = [...document.querySelectorAll('button')].find(b => b.textContent.startsWith('Install ('));
        if (!consent.checked || !install.disabled) throw Error('Unavailable installer became enabled');
      }
      check(true);
      click(texture);
      check(false);
      click(texture);
      check(true);
      document.body.dataset.test = 'passed';
    `,
  },
  jsx: 'automatic', bundle: true, minify: true, outfile: process.argv[2],
});
