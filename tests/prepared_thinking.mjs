import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('Chat offers Thinking for the four reasoning workloads without unlocking their profiles', async (t) => {
  const server = await createServer({
    root: fileURLToPath(new URL('..', import.meta.url)), configFile: false, appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null }, optimizeDeps: { noDiscovery: true },
  });
  t.after(() => server.close());
  globalThis.window = { electronAPI: { modelWorkloads: { requestSettingsOnly: true } } };
  t.after(() => { delete globalThis.window; });
  const { ThinkingControl } = await server.ssrLoadModule('/renderer/src/components/layout/ThinkingControl.tsx');
  const { standaloneWorkloadSource } = await server.ssrLoadModule('/src/api/modelWorkloads.ts');
  const prepared = (modelId) => ({
    id: `workload-${modelId}`, kind: 'llama-cpp', protocol: 'openai-chat', baseUrl: 'http://127.0.0.1:6769/v1',
  });
  const render = (modelId, source = prepared(modelId)) =>
    renderToStaticMarkup(createElement(ThinkingControl, { modelId, source }));
  for (const id of ['qwen4-35b-a3b-q4', 'qwen3-omni-30b-q8', 'deepseek-v4-flash-0731-q2', 'mimo-v26-flash-mxfp4']) {
    assert.match(render(id), /Thinking level: Model default/);
    assert.equal(standaloneWorkloadSource(prepared(id)), false);
  }
  for (const id of ['qwen3-coder-30b-q8', 'qwen3-coder-next-80b-q4', 'mistral-small-4-119b-q4',
    'devstral-2-123b-q4', 'laguna-s-21-118b-iq4']) assert.equal(render(id), '');
  const id = 'qwen4-35b-a3b-q4';
  assert.equal(render(id, prepared('qwen3-omni-30b-q8')), '');
  assert.equal(render(id, { ...prepared(id), baseUrl: 'https://example.invalid/v1' }), '');
  assert.equal(render(id, { ...prepared(id), kind: 'beholdd' }), '');
  assert.equal(render(id, { ...prepared(id), protocol: 'openai-responses' }), '');
  assert.match(render(id, { ...prepared(id), id: 'local-llama' }), /Thinking level: Model default/);
});
