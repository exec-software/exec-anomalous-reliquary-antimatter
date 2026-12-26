import type { SessionInfo } from '../main/terminal';
import { desktopWindowAuthority } from './desktopWindow';
import { BridgeError, emitTerminalCommand, emitTerminalData, emitTerminalExit, invoke } from './transport';

type TerminalOptions = { cwd?: string | null; cols?: number; rows?: number };
type TerminalExit = NonNullable<SessionInfo['exit']>;
type Readout = { data: string; start: number; next: number; exit: TerminalExit | null };
type TerminalSize = { cols: number; rows: number };

interface Stream {
  cursor: number;
  offset: number;
  history: string;
  finished: boolean;
  stopping: boolean;
  timer?: number;
  reading?: Promise<boolean>;
  size?: TerminalSize;
  input: Promise<void>;
}

const streams = new Map<string, Stream>();
const readBurst = 18;
const historyLimit = 200_000;
const writeLimit = 4096;
const delay = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));
let commandPage = '';
const announcedCommands = new Set<string>();

export function setCommandTerminalPage(page: string): void {
  if (page === commandPage) return;
  commandPage = page;
  announcedCommands.clear();
  for (const [id, stream] of streams) {
    if (!id.startsWith('command-')) continue;
    window.clearTimeout(stream.timer);
    stream.finished = true;
    stream.history = '';
    streams.delete(id);
  }
}

async function commandTerminalCall<T>(operation: string, ...args: unknown[]): Promise<T> {
  const channel = `terminal:command-${operation}`;
  const owner = desktopWindowAuthority();
  const page = commandPage;
  if (!owner || !page) throw new BridgeError(channel, 403, 'Command terminals belong to their Antimatter desktop page.');
  const result = await invoke<T>(channel, owner, page, ...args);
  if (page !== commandPage || owner !== desktopWindowAuthority()) {
    throw new BridgeError(channel, 403, 'The command terminal’s desktop page changed.');
  }
  return result;
}

function callTerminal<T>(operation: string, id: string, ...args: unknown[]): Promise<T> {
  return id.startsWith('command-')
    ? commandTerminalCall<T>(operation, id, ...args)
    : invoke<T>(`terminal:${operation}`, id, ...args);
}

async function commandTerminals(): Promise<SessionInfo[]> {
  return commandPage ? commandTerminalCall<SessionInfo[]>('list') : [];
}

export async function announceCommandTerminal(activityId: string): Promise<void> {
  const commands = await commandTerminals();
  const session = commands.find((entry) => entry.activityId === activityId);
  if (!session || announcedCommands.has(session.id)) return;
  for (const id of announcedCommands) if (!commands.some((entry) => entry.id === id)) announcedCommands.delete(id);
  announcedCommands.add(session.id);
  emitTerminalCommand(session);
  if (session.needsInput && !session.exit) void commandTerminalCall('present', session.id).catch(() => {});
}

function streamFor(id: string): Stream {
  const existing = streams.get(id);
  if (existing) return existing;
  while (streams.size >= 16) {
    const completed = [...streams].find(([, stream]) => stream.finished);
    if (!completed) break;
    streams.delete(completed[0]);
  }
  const stream: Stream = { cursor: 0, offset: 0, history: '', finished: false, stopping: false, input: Promise.resolve() };
  streams.set(id, stream);
  return stream;
}

function historyTail(data: string): string {
  if (data.length <= historyLimit) return data;
  const end = data.length - historyLimit;
  const first = data.charCodeAt(end);
  return data.slice(first >= 0xdc00 && first <= 0xdfff ? end + 1 : end);
}

function read(id: string, stream: Stream): Promise<boolean> {
  if (stream.finished) return Promise.resolve(false);
  if (stream.reading) return stream.reading;
  const from = stream.cursor;
  stream.reading = callTerminal<Readout>('read', id, from).then(({ data, start, next, exit }) => {
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(next) || start < from || next < start) {
      throw new Error('The terminal returned an invalid output position.');
    }
    stream.cursor = next;
    // The server's cursor counts raw bytes. xterm replay uses the UTF-16 length of
    // the decoded output, including any replacements for malformed characters.
    const output = start > from ? `\x1b[0m\r\n[Earlier terminal output was discarded.]\r\n${data}` : data;
    if (output) {
      stream.offset += output.length;
      stream.history = historyTail(stream.history + output);
      emitTerminalData(id, output, stream.offset);
    }
    if (exit) {
      stream.finished = true;
      emitTerminalExit(id, exit);
    }
    return next > from;
  }).finally(() => { stream.reading = undefined; });
  return stream.reading;
}

function watch(id: string, stream: Stream, ms = 45): void {
  if (stream.finished || stream.timer !== undefined) return;
  stream.timer = window.setTimeout(() => {
    stream.timer = undefined;
    void read(id, stream).then((advanced) => watch(id, stream, advanced ? 20 : 125)).catch((error: unknown) => {
      if (error instanceof BridgeError && (error.status === 0 || error.status >= 500)) watch(id, stream, 500);
      else stream.finished = true;
    });
  }, ms);
}

async function create(options: TerminalOptions): Promise<SessionInfo> {
  const info = await invoke<SessionInfo>('terminal:create', { ...options, cwd: options.cwd ?? null });
  watch(info.id, streamFor(info.id));
  return info;
}

async function snapshot(id: string): Promise<{ data: string; offset: number }> {
  const stream = streamFor(id);
  // Drain the retained ring on attachment without waiting for a noisy shell to go idle.
  for (let batch = 0; batch < readBurst && !stream.finished; batch++) {
    if (!await read(id, stream)) break;
  }
  watch(id, stream);
  return { data: stream.history, offset: stream.offset };
}

function queue(stream: Stream, operation: () => Promise<void>): Promise<void> {
  const pending = stream.input.then(async () => {
    if (!stream.finished && !stream.stopping) await operation();
  });
  stream.input = pending.catch(() => {});
  return pending;
}

function write(id: string, data: string): Promise<void> {
  const stream = streamFor(id);
  const bytes = new TextEncoder().encode(data);
  const pending = queue(stream, async () => {
    for (let offset = 0; offset < bytes.length && !stream.finished && !stream.stopping; offset += writeLimit) {
      let hex = '';
      for (const byte of bytes.subarray(offset, offset + writeLimit)) hex += byte.toString(16).padStart(2, '0');
      for (let attempt = 0; !stream.finished && !stream.stopping; attempt++) {
        try {
          await callTerminal('write', id, hex);
          break;
        } catch (error) {
          if (stream.finished || stream.stopping) return;
          if (!(error instanceof BridgeError) || error.status !== 429 || attempt === 20) throw error;
          await delay(50);
        }
      }
    }
  });
  if (!stream.finished && !stream.stopping) {
    window.clearTimeout(stream.timer);
    stream.timer = undefined;
    watch(id, stream, 0);
  }
  return pending;
}

function resize(id: string, cols: number, rows: number): Promise<void> {
  const stream = streamFor(id);
  if (stream.size?.cols === cols && stream.size.rows === rows) return Promise.resolve();
  const size = { cols, rows };
  stream.size = size;
  return queue(stream, async () => {
    if (stream.size !== size) return;
    try {
      await callTerminal('resize', id, cols, rows);
    } catch (error) {
      if (stream.size === size) stream.size = undefined;
      throw error;
    }
  });
}

async function kill(id: string): Promise<void> {
  const stream = streams.get(id);
  if (stream) stream.stopping = true;
  try {
    await callTerminal('kill', id);
  } catch (error) {
    if (stream) stream.stopping = false;
    throw error;
  }
}

async function openExternal(directory: string): Promise<void> {
  const { receipt } = await invoke<{ receipt: string }>('terminal:openExternal', directory);
  const deadline = performance.now() + 15_000;
  while (performance.now() < deadline) {
    const { done } = await invoke<{ done: boolean }>('terminal:openExternal-poll', receipt);
    if (done) return;
    await delay(50);
  }
  throw new Error('This external terminal request has expired.');
}

export const terminalBridge = {
  create,
  openExternal,
  list: async () => [...await invoke<SessionInfo[]>('terminal:list'), ...await commandTerminals().catch(() => [])],
  snapshot,
  history: async (id: string) => (await snapshot(id)).data,
  write,
  resize,
  kill,
};
