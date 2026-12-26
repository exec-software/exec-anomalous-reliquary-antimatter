import {
  findStage, findTarget, parseEngineWorkspace, stageOrder, WORKSPACE_MANIFEST,
  type EngineWorkspace, type PipelineRun, type PipelineState, type TargetState,
} from '../api/engineWorkspace';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';
import { currentEditorWorkspace } from './workspace';

type Editor = NonNullable<ReturnType<typeof currentEditorWorkspace>>;
type Location = { openedAt: string; searched: string; levelsUp: number; suggestedTargetId: string | null; selectedTargetId?: string | null };
type Snapshot = Location & { source: string; digest: string; root: string; states: TargetState[] };
type Payload = Location & { error: string | null; workspace: EngineWorkspace | null; states: TargetState[] };
type Session = { editor: Editor; digest: string; payload: Payload; stale?: boolean };
type Context = Session & { manifest: EngineWorkspace };
type Command = { targetId: string; stageId: string; options?: Record<string, number>; includePrerequisites?: boolean };
type Launch = { targetId: string; launchId: string; arguments?: string[] };
type Chain = { editor: Editor; cancelled: boolean; runId?: string };
type WireState = { active: PipelineRun | null; recent: { id: string }[]; blocked: string | null };
const blank = (): PipelineState => ({ active: null, recent: [], blocked: null });
const listeners = new Set<(next: PipelineState) => void>();
const history = new Map<string, PipelineRun>();
let cached: Session | undefined;
let chain: Chain | undefined;
let current: Editor | undefined;
let observing: PipelineRun | null = null;
let loading: { editor: Editor; result: Promise<Payload> } | undefined;
let sequence = 0;

function assertCurrent(editor: Editor): void {
  if (currentEditorWorkspace() !== editor) throw new Error('The Code workspace changed.');
}

async function request<T>(editor: Editor, action: string, input: unknown, privileged = false): Promise<T> {
  const owner = privileged ? [await waitForDesktopWindowAuthority()] : [];
  assertCurrent(editor);
  const result = await invoke<T>('nib-engine:' + action, editor.root, editor.threadId ?? '', editor.identity, input, ...owner);
  assertCurrent(editor);
  return result;
}

function invalidate(editor: Editor) {
  if (cached?.editor === editor) cached.stale = true;
  // An outstanding scan can still describe the tree before the job ended.
  if (loading?.editor === editor) loading = undefined;
}

async function workspace(refresh = false): Promise<Payload> {
  const editor = currentEditorWorkspace();
  const empty: Payload = {
    workspace: null, error: null, states: [], searched: editor ? editor.root + '/' + WORKSPACE_MANIFEST : '',
    openedAt: editor?.root ?? '', levelsUp: 0, suggestedTargetId: null,
  };
  if (!editor) return empty;
  if (loading?.editor === editor) return loading.result;
  if (!refresh && cached?.editor === editor && !cached.stale) return cached.payload;

  // Coalesce panel, target and explicit refresh reads. Workspace changes and
  // completed jobs detach an old read, whose callers then join the fresh scan.
  const result: Promise<Payload> = request<Snapshot | null>(editor, 'workspace', {}).then((snapshot): Payload | Promise<Payload> => {
    assertCurrent(editor);
    if (loading?.result !== result) return workspace();
    cached = undefined;
    if (!snapshot) return empty;
    const { source, root, digest, ...details } = snapshot;
    // The service reopens this exact manifest on every execution request.
    const parsed = parseEngineWorkspace(source, root, snapshot.searched);
    const payload = { ...details, workspace: parsed, error: null };
    cached = { editor, digest, payload };
    return payload;
  }).catch((error) => {
    if (currentEditorWorkspace() === editor && loading?.result !== result) return workspace();
    if (loading?.result === result) cached = undefined;
    return { ...empty, error: error instanceof Error ? error.message : 'Could not load the Nib manifest.' };
  }).finally(() => {
    if (loading?.result === result) loading = undefined;
  });
  loading = { editor, result };
  return result;
}

async function session(): Promise<Context> {
  const editor = currentEditorWorkspace();
  if (editor && (loading?.editor === editor || (cached?.editor === editor && cached.stale))) {
    const payload = await workspace();
    assertCurrent(editor);
    if (payload.error) throw new Error(payload.error);
  }
  const saved = cached;
  const manifest = saved?.payload.workspace;
  if (!saved || !manifest) throw new Error('Open and refresh a Nib workspace in Code first.');
  assertCurrent(saved.editor);
  return { ...saved, manifest };
}

async function readState(executing?: string): Promise<PipelineState> {
  const editor = currentEditorWorkspace();
  if (current !== editor) {
    history.clear();
    observing = null;
    current = editor;
  }
  if (!editor) return blank();
  const wire = await request<WireState>(editor, 'state', {});
  // A short command can finish before its first poll. A reloaded desktop
  // can also inherit a running command without the original local chain.
  const tracked = executing ?? (observing?.what === 'version-gate' ? undefined : observing?.id);
  if (tracked && tracked !== wire.active?.id) invalidate(editor);
  observing = wire.active;
  // The service transmits each completed log once. Never resend ten full
  // logs on every tick of a busy compiler.
  const recent: PipelineRun[] = [];
  for (const { id } of wire.recent) {
    const job = history.get(id) ?? await request<PipelineRun | null>(editor, 'run', { runId: id });
    if (job) {
      history.set(id, job);
      recent.push(job);
    }
  }
  for (const id of history.keys()) if (!recent.some((job) => job.id === id)) history.delete(id);
  return { ...wire, recent };
}

async function publish(executing?: string): Promise<PipelineState> {
  const revision = ++sequence;
  const state = await readState(executing);
  if (revision === sequence) for (const listener of listeners) listener(state);
  return state;
}

async function start<T>(operation: (token: Chain, context: Context) => Promise<T>): Promise<T> {
  if (chain) throw new Error('A Nib pipeline is already running.');
  const editor = currentEditorWorkspace();
  if (!editor) throw new Error('Open and refresh a Nib workspace in Code first.');
  const token: Chain = { editor, cancelled: false };
  chain = token;
  try {
    const context = await session();
    assertCurrent(editor);
    if (token.cancelled) throw new Error('The Nib pipeline was cancelled.');
    return await operation(token, context);
  } finally {
    if (chain === token) chain = undefined;
  }
}

async function execute(token: Chain, context: Context, action: string, input: object): Promise<PipelineRun> {
  if (token.cancelled) throw new Error('The Nib pipeline was cancelled.');
  const { editor } = token;
  token.runId = undefined;
  const runId = await request<string>(editor, action, { ...input, digest: context.digest, root: context.manifest.root }, true);
  token.runId = runId;
  if (token.cancelled) await request(editor, 'cancel', { runId }, true);
  for (;;) {
    const state = await publish(action === 'version-gate' ? undefined : runId);
    const done = state.recent.find((job) => job.id === runId);
    if (done) return done;
    if (state.active?.id !== runId) throw new Error('The Nib job is no longer available.');
    await new Promise<void>((resolve) => window.setTimeout(resolve, 250));
    assertCurrent(editor);
  }
}

export const nibEngine = {
  workspace,
  async target(targetId: string, refresh?: boolean) {
    const state = (await workspace(refresh)).states.find((entry) => entry.targetId === targetId);
    if (!state) throw new Error('Unknown Nib target.');
    return state;
  },
  async select(targetId: string | null) {
    const { editor, payload } = await session();
    const selected = await request<boolean>(editor, 'select', { targetId });
    if (selected) payload.selectedTargetId = targetId;
    return selected;
  },
  async versionGate(targetId: string): Promise<TargetState['version']> {
    const { status, run } = await start(async (token, context) => {
      const status = context.payload.states.find((entry) => entry.targetId === targetId);
      if (!status) throw new Error('Unknown Nib target.');
      return { status, run: await execute(token, context, 'version-gate', { targetId }) };
    });
    const version: TargetState['version'] = {
      version: status.version.version,
      gate: run.phase === 'done' ? 'pass' : run.phase === 'cancelled' ? 'unknown' : 'fail',
      detail: run.output.slice(-3).join(' ').trim().slice(0, 400) || run.error ||
        (run.phase === 'done' ? 'The version gate passes.' : 'The version gate was cancelled.'),
    };
    status.version = version;
    return version;
  },
  async build(request: Command) {
    const runs = await start(async (token, context) => {
      const target = findTarget(context.manifest, request.targetId);
      const stage = target && findStage(context.manifest, target, request.stageId);
      if (!stage || !target) throw new Error('This target does not declare that build stage.');
      const steps = request.includePrerequisites ? stageOrder(context.manifest, target, stage.id) : [stage];
      const jobs: PipelineRun[] = [];
      for (const step of steps) {
        if (token.cancelled) break;
        const run = await execute(token, context, 'build', { targetId: target.id, stageId: step.id, options: request.options ?? {} });
        jobs.push(run);
        if (run.phase !== 'done') break;
      }
      return jobs;
    });
    return runs.map((run) => run.id);
  },
  async launch(input: Launch) {
    const [run] = await start(async (token, context) => [await execute(token, context, 'launch', input)]);
    return run.id;
  },
  async cancel() {
    const editor = currentEditorWorkspace();
    if (!editor) return false;
    if (chain?.editor === editor) chain.cancelled = true;
    const runId = chain?.editor === editor ? chain.runId : (await readState()).active?.id;
    return runId ? request<boolean>(editor, 'cancel', { runId }, true) : false;
  },
  state: () => readState(),
  async run(runId: string) {
    const editor = currentEditorWorkspace();
    return editor ? request<PipelineRun | null>(editor, 'run', { runId }) : null;
  },
  async openDiagnostic(file: string, line: number | null) {
    const { editor, manifest } = await session();
    const absolute = file.startsWith('/') ? file : manifest.root + '/' + file;
    const path = await request<string>(editor, 'open-diagnostic', { file: absolute });
    const { actions, environmentSnapshot } = await import('../../renderer/src/environment/store');
    assertCurrent(editor);
    const code = environmentSnapshot();
    if (code.root !== editor.root || code.rootIdentity !== editor.identity) throw new Error('Open this workspace in Code first.');
    await actions.reveal(path, line && Number.isSafeInteger(line) && line > 0 ? line : 1);
    assertCurrent(editor);
    if (environmentSnapshot().activePath !== path) throw new Error('Code could not open this diagnostic.');
    return { opened: 'editor', path: absolute };
  },
  onPipeline(callback: (state: PipelineState) => void) {
    listeners.add(callback);
    // A reloaded window may inherit a supervised job without its original
    // chain. Follow that job only while it is active and the panel is open.
    let pending = false;
    const timer = window.setInterval(() => {
      if (pending || chain || !observing || current !== currentEditorWorkspace()) return;
      pending = true;
      void publish().catch(() => {}).finally(() => { pending = false; });
    }, 500);
    return () => { window.clearInterval(timer); listeners.delete(callback); };
  },
  onWorkspaceChanged(callback: (payload: unknown) => void) {
    let previous = currentEditorWorkspace();
    const timer = window.setInterval(() => {
      const next = currentEditorWorkspace();
      if (previous === next) return;
      if (previous) invalidate(previous);
      previous = next;
      callback(next);
    }, 350);
    return () => window.clearInterval(timer);
  },
};
