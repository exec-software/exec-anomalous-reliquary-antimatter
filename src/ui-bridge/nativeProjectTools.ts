import { NATIVE_PROJECT_IPC, type NativeAction, type NativeBuildRequest, type NativeBuildResult, type NativeProject, type NativeRunResult } from '../api/nativeProject';
import { projectTerminalSize, trackProjectRun } from './projectTools';
import { BridgeError, emitNativeProjectProgress, invoke } from './transport';
import { currentEditorWorkspace } from './workspace';

type Action = NativeAction | 'run';
type JobResult = NativeBuildResult | (NativeRunResult & { receipt?: string });
type JobStart = { receipt: string };
type JobChunk = { output: string; outputNext: number } & ({ done: false } | { done: true; result: JobResult });
type Job = { start: Promise<JobStart>; complete: Promise<JobResult>; stopping: boolean; terminal?: ReturnType<typeof projectTerminalSize> };

let activeJob: Job | undefined;

const delay = () => new Promise<void>((resolve) => window.setTimeout(resolve, 120));

export async function inspectNativeProject(source?: string): Promise<NativeProject | null> {
  const workspace = currentEditorWorkspace();
  if (!workspace) return null;
  const project = await invoke<NativeProject | null>(NATIVE_PROJECT_IPC.inspect, source ?? '',
    workspace.root, workspace.threadId ?? '', workspace.identity);
  return currentEditorWorkspace() === workspace ? project : null;
}

async function monitorJob(job: Job, receipt: string, action: Action, root: string,
  sameWorkspace: () => boolean): Promise<JobResult> {
  let offset = 0;
  let misses = 0;
  let programReceipt: string | undefined;
  try {
    for (;;) {
      let chunk: JobChunk;
      try {
        chunk = await invoke<JobChunk>('native-project:poll', receipt, offset);
      } catch (error) {
        if (!(error instanceof BridgeError) || error.status !== 0 || ++misses >= 4) throw error;
        await delay();
        continue;
      }
      misses = 0;
      offset = chunk.outputNext;
      if (chunk.done && 'build' in chunk.result) programReceipt = chunk.result.receipt;
      if (!sameWorkspace()) throw new Error('The Code workspace changed.');
      if (chunk.output) emitNativeProjectProgress({ root, action: action === 'run' ? 'build' : action, output: chunk.output });
      if (chunk.done) {
        const result = chunk.result;
        if ('build' in result && result.run) {
          if (!programReceipt) throw new Error('Code did not receive the native program session.');
          if (job.stopping) {
            await invoke('nil-project:cancel', programReceipt);
            return { build: result.build };
          }
          trackProjectRun(programReceipt, result.run, job.terminal);
        }
        return result;
      }
      await delay();
    }
  } catch (error) {
    if (programReceipt) await invoke('nil-project:cancel', programReceipt).catch(() => {});
    else await invoke(NATIVE_PROJECT_IPC.cancel, receipt).catch(() => {});
    throw error;
  }
}

async function startJob(action: Action, input: NativeBuildRequest): Promise<JobResult> {
  if (activeJob) throw new Error('A native project command is already running.');
  const workspace = currentEditorWorkspace();
  if (!workspace || workspace.root !== input.root) throw new Error('Open the Code workspace before building a project.');
  const terminal = action === 'run' ? projectTerminalSize() : undefined;
  const start = invoke<JobStart>('native-project:start', action, input, workspace.threadId ?? '', workspace.identity,
    ...(terminal ? [terminal] : []));
  const job: Job = {
    start, terminal, stopping: false,
    complete: start.then(({ receipt }) => monitorJob(job, receipt, action, workspace.root, () => currentEditorWorkspace() === workspace))
      .finally(() => { if (activeJob === job) activeJob = undefined; }),
  };
  activeJob = job;
  return job.complete;
}

export async function buildNativeProject(input: NativeBuildRequest): Promise<NativeBuildResult> {
  const result = await startJob(input.action, input);
  if ('build' in result) throw new Error('Code received an unexpected native build result.');
  return result;
}

export async function runNativeProject(input: NativeBuildRequest): Promise<NativeRunResult> {
  const result = await startJob('run', { ...input, action: 'build' });
  if (!('build' in result)) throw new Error('Code received an unexpected native run result.');
  return result;
}

export async function cancelNativeProject(): Promise<void> {
  const job = activeJob;
  if (!job) return;
  job.stopping = true;
  try {
    const request = await job.start.catch(() => null);
    if (request) await invoke(NATIVE_PROJECT_IPC.cancel, request.receipt);
  } catch (error) {
    if (activeJob === job) throw error;
  }
  await job.complete.catch(() => {});
}
