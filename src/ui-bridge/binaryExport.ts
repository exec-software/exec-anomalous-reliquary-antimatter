import { invoke } from './transport';

const ENCODED_CHUNK_SIZE = 262_144;
const BINARY_CHUNK_SIZE = ENCODED_CHUNK_SIZE / 4 * 3;

export function* base64ExportChunks(encoded: string): Generator<string> {
  for (let start = 0; start < encoded.length; start += ENCODED_CHUNK_SIZE) {
    yield encoded.slice(start, start + ENCODED_CHUNK_SIZE);
  }
}

export function* byteExportChunks(bytes: Uint8Array): Generator<string> {
  for (let start = 0; start < bytes.length; start += BINARY_CHUNK_SIZE) {
    const end = Math.min(bytes.length, start + BINARY_CHUNK_SIZE);
    const parts: string[] = [];
    for (let part = start; part < end; part += 32_768) {
      parts.push(String.fromCharCode(...bytes.subarray(part, Math.min(end, part + 32_768))));
    }
    yield btoa(parts.join(''));
  }
}

export async function saveBinaryExport(
  channel: string, owner: string, args: unknown[], bytes: number, chunks: Iterable<string>,
): Promise<boolean> {
  const id = await invoke<string>(`${channel}-begin`, owner, ...args, bytes);
  try {
    let written = 0;
    for (const chunk of chunks) {
      written = await invoke<number>(`${channel}-chunk`, owner, id, written, chunk);
    }
    await invoke(`${channel}-choose`, owner, id);
    const until = Date.now() + 300_000;
    while (Date.now() < until) {
      const reply = await invoke<{ done: boolean; saved?: boolean }>(`${channel}-poll`, owner, id);
      if (reply.done) return reply.saved === true;
      await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
    }
    throw new Error('The save dialog expired.');
  } catch (cause) {
    await invoke(`${channel}-discard`, owner, id).catch(() => undefined);
    throw cause;
  }
}
