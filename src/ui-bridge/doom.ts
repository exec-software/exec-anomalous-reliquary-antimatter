import {
  MAX_WAD_BYTES, validateDoomGameId, validateDoomSaves,
  type DoomAPI, type DoomWad,
} from '../api/doom';
import { byteExportChunks } from './binaryExport';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke, requestBridge } from './transport';

type GameTransfer = { id: string; bytes: number };
type WadTransfer = Omit<DoomWad, 'bytes'> & { transfer: GameTransfer };

const READ_CHUNK = 1024 * 1024;
const WRITE_CHUNK = 256 * 1024;
const SAVE_LIMIT = 12 * 1024 * 1024;

function gameWindow() {
  return waitForDesktopWindowAuthority('Open the Antimatter desktop window to use the game panel.');
}

async function readTransfer(owner: string, ticket: GameTransfer, limit: number): Promise<Uint8Array<ArrayBuffer>> {
  try {
    if (!Number.isSafeInteger(ticket.bytes) || ticket.bytes < 1 || ticket.bytes > limit) {
      throw new Error('The game transfer exceeds its allowed size.');
    }
    const bytes = new Uint8Array(ticket.bytes);
    for (let offset = 0; offset < bytes.length; offset += READ_CHUNK) {
      const response = await requestBridge('doom:read', [owner, ticket.id, offset], 'application/octet-stream');
      if (!response.ok || response.headers.get('Content-Type') !== 'application/octet-stream') {
        const failure = await response.json().catch(() => null) as { error?: string } | null;
        throw new Error(failure?.error ?? 'Could not read the game transfer.');
      }
      const chunk = new Uint8Array(await response.arrayBuffer());
      if (chunk.length !== Math.min(READ_CHUNK, bytes.length - offset)) {
        throw new Error('The game transfer was incomplete.');
      }
      bytes.set(chunk, offset);
    }
    return bytes;
  } catch (error) {
    await invoke('doom:discard', owner, ticket.id).catch(() => undefined);
    throw error;
  }
}

async function readAsset(owner: string, asset: string, size: number) {
  const ticket = await invoke<GameTransfer>('doom:runtime', owner, asset);
  return readTransfer(owner, ticket, size);
}

export const doom: DoomAPI = {
  runtime: async () => {
    const owner = await gameWindow();
    const javascript = new TextDecoder('utf-8', { fatal: true }).decode(await readAsset(owner, 'javascript', 512 * 1024));
    const wasm = await readAsset(owner, 'wasm', 8 * 1024 * 1024);
    const data = await readAsset(owner, 'data', 40 * 1024 * 1024);
    return { javascript, wasm, data };
  },
  chooseWad: async () => {
    const owner = await gameWindow();
    const receipt = await invoke<string>('doom:choose-wad', owner);
    const until = Date.now() + 300_000;
    while (Date.now() < until) {
      const reply = await invoke<{ done: boolean; wad?: WadTransfer | null }>('doom:poll-wad', owner, receipt);
      if (reply.done) {
        if (!reply.wad) return null;
        const { name, gameId, transfer } = reply.wad;
        return { name, gameId: validateDoomGameId(gameId), bytes: await readTransfer(owner, transfer, MAX_WAD_BYTES) };
      }
      await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
    }
    throw new Error('The game file chooser expired.');
  },
  openSession: async (gameId) => {
    const owner = await gameWindow();
    const session = await invoke<{ token: string; gameId: string; transfer: GameTransfer }>(
      'doom:open-session', owner, validateDoomGameId(gameId),
    );
    const encoded = new TextDecoder('utf-8', { fatal: true }).decode(await readTransfer(owner, session.transfer, SAVE_LIMIT));
    const files = JSON.parse(encoded) as { name: string; base64: string }[];
    const saves = validateDoomSaves(files.map(({ name, base64 }) => ({
      name, bytes: Uint8Array.from(atob(base64), (byte) => byte.charCodeAt(0)),
    })));
    return { token: session.token, gameId: validateDoomGameId(session.gameId), saves };
  },
  save: async (token, input) => {
    const owner = await gameWindow();
    const files = validateDoomSaves(input).map(({ name, bytes }) => ({
      name, base64: Array.from(byteExportChunks(bytes)).join(''),
    }));
    const contents = JSON.stringify(files);
    const upload = await invoke<string>('doom:save-begin', owner, token, contents.length);
    try {
      for (let offset = 0; offset < contents.length; offset += WRITE_CHUNK) {
        await invoke('doom:save-chunk', owner, upload, offset, contents.slice(offset, offset + WRITE_CHUNK));
      }
      await invoke('doom:save-finish', owner, upload);
    } catch (error) {
      await invoke('doom:save-cancel', owner, upload).catch(() => undefined);
      throw error;
    }
  },
};
