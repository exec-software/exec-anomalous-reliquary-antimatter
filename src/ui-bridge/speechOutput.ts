import { desktopWindowAuthority } from './desktopWindow';
import { invoke, requestBridge } from './transport';
import type { DictationSettings } from './dictation';
import type { VoicePcmChunk } from '../api/voice';

export interface SpeechSettings {
  sourceId: string;
  model: string;
  voice: string;
  allowRemote?: boolean;
  sources: DictationSettings["sources"];
}

function authority() {
  const owner = desktopWindowAuthority();
  if (!owner) throw new Error('Open the Antimatter desktop window for speech output.');
  return owner;
}

export const speechOutputClient = {
  settings: () => invoke<SpeechSettings>('speech:settings', authority()),
  configure: (settings: Omit<SpeechSettings, 'sources'>) =>
    invoke<SpeechSettings>('speech:configure', authority(), settings),
  prepare: (threadId: string) => invoke<string>('speech:prepare', authority(), threadId),
  async *stream(threadId: string, text: string, binding: string, signal: AbortSignal): AsyncIterable<VoicePcmChunk> {
    signal.throwIfAborted();
    const owner = authority();
    const receipt = await invoke<string>('speech:stream-begin', owner, threadId, text, binding);
    const cancel = () => { void invoke('speech:cancel', owner, receipt).catch(() => undefined); };
    if (signal.aborted) { cancel(); signal.throwIfAborted(); }
    signal.addEventListener('abort', cancel, { once: true });
    let complete = false;
    let cursor = 0;
    try {
      while (!complete) {
        signal.throwIfAborted();
        const reply = await invoke<null | { done: true } | (VoicePcmChunk & { cursor: number })>(
          'speech:stream-next', owner, receipt, cursor);
        signal.throwIfAborted();
        if (!reply) {
          await new Promise<void>(resolve => window.setTimeout(resolve, 35));
          continue;
        }
        if ('done' in reply) { complete = true; return; }
        if (reply.cursor !== cursor + 1) throw new Error('The speech stream delivered an invalid chunk.');
        cursor = reply.cursor;
        yield reply;
      }
    } finally {
      signal.removeEventListener('abort', cancel);
      if (!complete) cancel();
    }
  },
  async synthesize(threadId: string, text: string, binding: string, signal: AbortSignal): Promise<ArrayBuffer> {
    const owner = authority();
    const receipt = await invoke<string>('speech:begin', owner, threadId, text, binding);
    const cancel = () => { void invoke('speech:cancel', owner, receipt).catch(() => undefined); };
    if (signal.aborted) { cancel(); throw new DOMException('Speech cancelled.', 'AbortError'); }
    signal.addEventListener('abort', cancel, { once: true });
    try {
      const expires = Date.now() + 40_000;
      while (Date.now() < expires) {
        signal.throwIfAborted();
        const response = await requestBridge('speech:poll', [owner, receipt], 'audio/wav, application/json', signal);
        if (response.ok && response.headers.get('Content-Type') === 'audio/wav') return response.arrayBuffer();
        const body = await response.json().catch(() => null) as { ok?: boolean; error?: string } | null;
        if (!response.ok || !body?.ok) throw new Error(body?.error || 'Could not receive the selected speech.');
        await new Promise<void>((resolve) => window.setTimeout(resolve, 60));
      }
      throw new Error('The speech request expired.');
    } catch (failure) {
      cancel();
      throw failure;
    } finally {
      signal.removeEventListener('abort', cancel);
    }
  },
};
