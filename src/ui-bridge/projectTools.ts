import { waitForDesktopWindowAuthority } from './desktopWindow';
import type { NilProjectDescription, NilProjectLanguage, NilProjectTarget } from '../api/nilProject';
import type { NyBuildResult, NyProjectResult } from '../api/ny';
import type { RunState } from '../../renderer/src/types';
import { BridgeError, emitEnvironmentRunExit, emitEnvironmentRunOutput, invoke } from './transport';
import { chooseProjectParent, currentEditorWorkspace } from './workspace';

type Action = 'describe' | 'check' | 'build' | 'run';
type Completed<T> = { done: true; result: T };
type Started<T> = Completed<T> | { done: false; receipt: string };
type Polled<T> = Completed<T> | { done: false };
type Build = { start: Promise<Started<NyBuildResult>>; complete: Promise<NyBuildResult> };
type StartedRun = { done: false; receipt: string; run: RunState };
type TerminalSize = { columns: number; rows: number };
type Run = { start: Promise<StartedRun>; complete: Promise<void>; terminalQueue: Promise<void>; stopping: boolean };
type RunChunk = {
  stdout: string;
  stderr: string;
  stdoutNext: number;
  stderrNext: number;
  exit: RunState['exit'];
};

let activeBuild: Build | undefined;
let activeRun: Run | undefined;
let lastRun: RunState | null = null;
let terminalSize: TerminalSize = { columns: 120, rows: 30 };

export function projectTerminalSize(): TerminalSize {
  return terminalSize;
}

function begin<T>(action: Action, source?: string, target?: NilProjectTarget, terminal?: TerminalSize): Promise<T> {
  const workspace = currentEditorWorkspace();
  if (!workspace) return Promise.reject(new Error('Open a Code workspace first.'));
  const args = [action, source ?? '', workspace.root, workspace.threadId ?? '', workspace.identity, target ?? ''];
  return terminal ? invoke('nil-project:start', ...args, terminal) : invoke('nil-project:start', ...args);
}

const delay = (milliseconds: number) => new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds));

async function complete<T>(start: Promise<Started<T>>): Promise<T> {
  const request = await start;
  if (request.done) return request.result;
  for (;;) {
    const state = await invoke<Polled<T>>('nil-project:poll', request.receipt);
    if (state.done) return state.result;
    await delay(140);
  }
}

export function describeNilProject(source?: string): Promise<NilProjectDescription | null> {
  if (!currentEditorWorkspace()) return Promise.resolve(null);
  return complete(begin<Started<NilProjectDescription | null>>('describe', source));
}

export async function createNilProject(name: string, language: NilProjectLanguage): Promise<NyProjectResult | null> {
  const selected = await chooseProjectParent();
  if (!selected) return null;
  return complete(invoke<Started<NyProjectResult>>('nil-project:create', selected, name, language));
}

function projectBuild(action: 'check' | 'build', source?: string, target?: NilProjectTarget): Promise<NyBuildResult> {
  if (activeBuild) return Promise.reject(new Error('A project check or build is already running.'));
  const start = begin<Started<NyBuildResult>>(action, source, target);
  const operation: Build = {
    start,
    complete: complete(start).finally(() => { if (activeBuild === operation) activeBuild = undefined; }),
  };
  activeBuild = operation;
  return operation.complete;
}

export function checkNilProject(source?: string): Promise<NyBuildResult> {
  return projectBuild('check', source);
}

export function buildNilProject(source?: string, target?: NilProjectTarget): Promise<NyBuildResult> {
  return projectBuild('build', source, target);
}

export async function cancelNilProject(): Promise<void> {
  const operation = activeBuild;
  if (!operation) return;
  const request = await operation.start.catch(() => null);
  if (request && !request.done) await invoke('nil-project:cancel', request.receipt);
  await operation.complete.catch(() => {});
}

export async function runNilProject(source?: string, target?: NilProjectTarget): Promise<RunState> {
  if (activeRun) throw new Error('A project is already running.');
  const start = begin<StartedRun>('run', source, target, terminalSize);
  trackRun(start);
  return (await start).run;
}

export async function runCodeCommand(command: string, label: string): Promise<RunState> {
  const workspace = currentEditorWorkspace();
  if (!workspace) throw new Error('Open a Code workspace first.');
  if (activeRun) throw new Error('A project is already running.');
  const size = terminalSize;
  const start = waitForDesktopWindowAuthority('Running a Code command requires the Antimatter desktop window.').then((owner) => {
    if (currentEditorWorkspace() !== workspace) throw new Error('The Code workspace changed before the command started.');
    return invoke<StartedRun>('env:run', owner, command, label, workspace.root, workspace.threadId ?? '', workspace.identity, size);
  });
  trackRun(start);
  return (await start).run;
}

const localCommands: Record<string, string> = {
  js: 'node', mjs: 'node', cjs: 'node', py: 'python3', sh: 'bash',
  rb: 'ruby', go: 'go run', php: 'php', lua: 'lua',
};

export async function suggestCodeCommand(path: string): Promise<string> {
  const name = path.split('/').at(-1) ?? '';
  const dot = name.lastIndexOf('.');
  const extension = dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
  if (['ny', 'matrix', 'mat', 'nil'].includes(extension)) return `ny run ${JSON.stringify(path)}`;
  return Object.hasOwn(localCommands, extension) ? `${localCommands[extension]} ${JSON.stringify(path)}` : '';
}

export function trackProjectRun(receipt: string, run: RunState, startingSize?: TerminalSize): void {
  if (activeRun) throw new Error('A project is already running.');
  trackRun(Promise.resolve({ done: false, receipt, run }));
  const size = terminalSize;
  if (run.terminal && startingSize !== size) void queueTerminal(async (_run, activeReceipt) => {
    if (size === terminalSize) await invoke('nil-project:resize-terminal', activeReceipt, size.columns, size.rows);
  }).catch(() => {});
}

function trackRun(start: Promise<StartedRun>): void {
  const operation: Run = {
    start,
    terminalQueue: Promise.resolve(),
    stopping: false,
    complete: start.then(monitorRun, () => {}).finally(() => {
      if (activeRun === operation) activeRun = undefined;
    }),
  };
  activeRun = operation;
}

async function monitorRun({ receipt, run }: StartedRun): Promise<void> {
  lastRun = run;
  let stdoutOffset = 0;
  let stderrOffset = 0;
  let misses = 0;
  // Give Code time to attach the run ID before emitting the first output.
  let wait = 90;
  for (;;) {
    await delay(wait);
    wait = run.terminal ? 40 : 90;
    let chunk: RunChunk;
    try {
      chunk = await invoke<RunChunk>('nil-project:read-run', receipt, stdoutOffset, stderrOffset);
    } catch (error) {
      if (error instanceof BridgeError && error.status === 0 && ++misses < 4) continue;
      await invoke('nil-project:cancel', receipt).catch(() => {});
      emitEnvironmentRunOutput(run.id, `\r\n${error instanceof Error ? error.message : String(error)}\r\n`);
      finishRun(run, { code: 1 });
      return;
    }
    misses = 0;
    stdoutOffset = chunk.stdoutNext;
    stderrOffset = chunk.stderrNext;
    if (chunk.stdout) emitEnvironmentRunOutput(run.id, chunk.stdout);
    if (chunk.stderr) emitEnvironmentRunOutput(run.id, chunk.stderr);
    if (chunk.exit) {
      finishRun(run, chunk.exit);
      return;
    }
  }
}

function finishRun(run: RunState, exit: NonNullable<RunState['exit']>): void {
  lastRun = { ...run, exit };
  emitEnvironmentRunExit(run.id, exit);
}

export function nilRunState(): Promise<RunState | null> {
  return Promise.resolve(lastRun);
}

export async function stopNilRun(): Promise<void> {
  const operation = activeRun;
  if (!operation) return;
  operation.stopping = true;
  const request = await operation.start.catch(() => null);
  try {
    if (request) await invoke('nil-project:cancel', request.receipt);
  } catch (error) {
    operation.stopping = false;
    throw error;
  }
  await operation.complete;
}

function queueTerminal(task: (run: Run, receipt: string) => Promise<void>): Promise<void> {
  const run = activeRun;
  if (!run || run.stopping) return Promise.resolve();
  const next = run.terminalQueue.then(async () => {
    const started = await run.start.catch(() => null);
    if (!started?.run.terminal || activeRun !== run || run.stopping) return;
    try {
      await task(run, started.receipt);
    } catch (error) {
      if (activeRun !== run || run.stopping) return;
      if (error instanceof BridgeError && [
        'This Code run has no open terminal.',
        'process.write_terminal: the process terminal is closed',
        'process.resize_terminal: the process terminal is closed',
      ].includes(error.message)) return;
      throw error;
    }
  });
  run.terminalQueue = next.catch(() => {});
  return next;
}

async function sendInputChunk(run: Run, receipt: string, hex: string): Promise<void> {
  for (let attempt = 0; activeRun === run && !run.stopping; attempt++) {
    try {
      await invoke('nil-project:write-terminal', receipt, hex);
      return;
    } catch (error) {
      if (!(error instanceof BridgeError) || error.status !== 429 || attempt === 20) throw error;
      // A full queue means the host rejected this entire chunk.
      await delay(50);
    }
  }
}

export function writeNilTerminal(data: string): Promise<void> {
  return queueTerminal(async (run, receipt) => {
    const bytes = new TextEncoder().encode(data);
    for (let offset = 0; offset < bytes.length && activeRun === run && !run.stopping; offset += 4096) {
      let hex = '';
      for (const byte of bytes.subarray(offset, offset + 4096)) hex += byte.toString(16).padStart(2, '0');
      await sendInputChunk(run, receipt, hex);
    }
  });
}

export function resizeNilTerminal(columns: number, rows: number): Promise<void> {
  const size = { columns: Math.min(4096, Math.max(2, columns)), rows: Math.min(4096, Math.max(2, rows)) };
  if (size.columns === terminalSize.columns && size.rows === terminalSize.rows) return Promise.resolve();
  terminalSize = size;
  return queueTerminal(async (_run, receipt) => {
    if (size === terminalSize) await invoke('nil-project:resize-terminal', receipt, size.columns, size.rows);
  });
}
