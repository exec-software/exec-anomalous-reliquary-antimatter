import type { Breakpoint, DebugState } from '../../renderer/src/types';
import { NATIVE_PROJECT_IPC, type NativeBuildRequest } from '../api/nativeProject';
import { BridgeError, emitDebugExit, emitDebugOutput, emitDebugState, invoke } from './transport';
import { currentEditorWorkspace } from './workspace';

type Started = { receipt: string; state: DebugState };
type CommandEvent = { type: 'command'; ticket: string; ok: boolean; value: unknown; error?: string };
type Update = {
  state: DebugState;
  events: ({ type: 'output'; data: string } | CommandEvent)[];
  next: number;
  done: boolean;
  exit?: { code: number; signal?: number } | null;
};
type Command = 'setBreakpoints' | 'continue' | 'pause' | 'next' | 'stepIn' | 'stepOut' | 'selectFrame' | 'evaluate';
type Workspace = NonNullable<ReturnType<typeof currentEditorWorkspace>>;
type Session = {
  workspace: Workspace;
  start: Promise<Started>;
  monitor: Promise<void>;
  commands: Promise<unknown>;
  replies: Map<string, CommandEvent>;
};

const stopped: DebugState = { phase: 'stopped', frames: [], variables: [], resolved: [], reason: null, error: null };
const delay = (milliseconds: number) => new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds));
let state = stopped;
let active: Session | undefined;

async function startDebug(workspace: Workspace, channel: string, ...args: unknown[]): Promise<DebugState> {
  if (active) throw new Error('A debug session is already running.');
  const start = invoke<Started>(channel, ...args).then(async (started) => {
    if (currentEditorWorkspace() !== workspace) {
      await invoke('nil-project:debug-stop', started.receipt).catch(() => {});
      throw new Error('The Code workspace changed.');
    }
    return started;
  });
  const session: Session = {
    workspace, start, commands: Promise.resolve(), replies: new Map(),
    monitor: start.then((started) => monitor(session, started), () => {}).finally(() => {
      if (active === session) active = undefined;
    }),
  };
  active = session;
  return (await start).state;
}

export async function debugNilProject(source: string | undefined, breakpoints: Breakpoint[]): Promise<DebugState> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');
  return startDebug(workspace, 'nil-project:debug-start', source ?? '', workspace.root, workspace.threadId ?? '',
    workspace.identity, breakpoints);
}

export async function codeFileDebuggable(path: string): Promise<boolean> {
  const workspace = currentEditorWorkspace();
  if (!workspace) return false;
  const ready = await invoke<boolean>('env:debuggable', path, workspace.root, workspace.threadId ?? '', workspace.identity);
  return currentEditorWorkspace() === workspace && ready;
}

export async function debugJavaScript(path: string, breakpoints: Breakpoint[]): Promise<DebugState> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open the Code workspace first.');
  return startDebug(workspace, 'env:debugStart', path, workspace.root, workspace.threadId ?? '', workspace.identity, breakpoints);
}

export async function debugNativeProject(input: NativeBuildRequest, breakpoints: Breakpoint[]): Promise<DebugState> {
  const workspace = currentEditorWorkspace();
  if (!workspace || input.root !== workspace.root) throw new Error('Open the Code workspace first.');
  return startDebug(workspace, NATIVE_PROJECT_IPC.debug, input, breakpoints, workspace.threadId ?? '', workspace.identity);
}

async function monitor(session: Session, started: Started): Promise<void> {
  state = started.state;
  let cursor = 0;
  let snapshots = JSON.stringify(state);
  let misses = 0;
  for (;;) {
    await delay(65);
    if (currentEditorWorkspace() !== session.workspace) {
      await invoke('nil-project:debug-stop', started.receipt).catch(() => {});
      state = stopped;
      emitDebugState(state);
      return;
    }
    let update: Update;
    try {
      update = await invoke<Update>('nil-project:debug-poll', started.receipt, cursor);
    } catch (error) {
      if (currentEditorWorkspace() !== session.workspace) continue;
      if (error instanceof BridgeError && error.status === 0 && ++misses < 4) continue;
      await invoke('nil-project:debug-stop', started.receipt).catch(() => {});
      state = { ...stopped, error: error instanceof Error ? error.message : String(error) };
      emitDebugState(state);
      if (state.error) emitDebugOutput(started.receipt, `${state.error}\r\n`);
      emitDebugExit(started.receipt, { code: 1 });
      return;
    }
    if (currentEditorWorkspace() !== session.workspace) continue;
    misses = 0;
    cursor = update.next;
    state = update.state;
    const snapshot = JSON.stringify(state);
    if (snapshot !== snapshots) {
      snapshots = snapshot;
      emitDebugState(state);
    }
    for (const event of update.events) {
      if (event.type === 'output') emitDebugOutput(started.receipt, event.data);
      else session.replies.set(event.ticket, event);
    }
    if (update.done) {
      if (state.error) emitDebugOutput(started.receipt, `${state.error}\r\n`);
      if (update.exit) emitDebugExit(started.receipt, update.exit);
      return;
    }
  }
}

export const currentDebugState = (): Promise<DebugState> => Promise.resolve(state);

export async function stopNilDebug(): Promise<void> {
  const session = active;
  if (!session) return;
  const started = await session.start.catch(() => null);
  if (started) await invoke('nil-project:debug-stop', started.receipt);
  await session.monitor;
}

async function command<T>(kind: Command, input: unknown, ifStopped: () => T): Promise<T> {
  const session = active;
  if (!session) return ifStopped();
  const next = session.commands.then(async () => {
    const started = await session.start;
    while (active === session && state.phase === 'starting') await delay(65);
    if (active !== session || currentEditorWorkspace() !== session.workspace || state.phase === 'stopped') return ifStopped();
    const ticket = await invoke<string>('nil-project:debug-command', started.receipt, kind, input);
    const deadline = performance.now() + 20_000;
    for (;;) {
      const reply = session.replies.get(ticket);
      if (reply) {
        session.replies.delete(ticket);
        if (!reply.ok) throw new Error(reply.error || 'The debugger could not complete the command.');
        return reply.value as T;
      }
      if (active !== session) return ifStopped();
      if (performance.now() >= deadline) throw new Error('The debugger did not answer the command.');
      await delay(35);
    }
  });
  session.commands = next.catch(() => {});
  return next;
}

export const debugBreakpoints = (breakpoints: Breakpoint[]): Promise<Breakpoint[]> =>
  command('setBreakpoints', breakpoints, () => []);

async function stateCommand(kind: Command, input: unknown = null): Promise<DebugState> {
  await command(kind, input, () => undefined);
  // An acknowledgement can precede another state change in the same poll.
  return state;
}

export const resumeNilDebug = (): Promise<DebugState> => stateCommand('continue');
export const pauseNilDebug = (): Promise<DebugState> => stateCommand('pause');
export const selectNilFrame = (frameId: string): Promise<DebugState> => stateCommand('selectFrame', frameId);
export const stepOverNilDebug = (): Promise<DebugState> => stateCommand('next');
export const stepIntoNilDebug = (): Promise<DebugState> => stateCommand('stepIn');
export const stepOutNilDebug = (): Promise<DebugState> => stateCommand('stepOut');
export const evaluateNilDebug = (expression: string, frameId?: string): Promise<string> => command('evaluate',
  { expression, frameId }, () => { throw new Error('Nothing is paused.'); });
