import { resolve } from 'node:path';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

const renderer = resolve(__dirname, 'renderer/src');

export default defineConfig({
  plugins: [react()],
  root: renderer,
  build: {
    outDir: resolve(__dirname, 'dist'),
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: resolve(renderer, 'index.html'),
        recovery: resolve(renderer, 'recovery.html'),
        about: resolve(renderer, 'about.html'),
        avatar: resolve(renderer, 'avatar.html'),
        detached: resolve(renderer, 'detached.html'),
        dictation: resolve(renderer, 'dictation.html'),
      },
      output: {
        manualChunks(id) {
          // nil-web serves rooted assets up to 2 MiB. Keep the renderer's
          // editor and terminal libraries in their own cacheable bundles.
          if (/\/node_modules\/(?:@codemirror\/|@lezer\/|codemirror\/)/.test(id)) return 'editor';
          if (id.includes('/node_modules/three/')) return 'model-viewport';
          if (id.includes('/node_modules/@xterm/')) return 'terminal';
        },
      },
    },
  },
});
