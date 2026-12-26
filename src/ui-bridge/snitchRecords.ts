import type {
  ItemKind, ItemStatus, ItemValue, PipelineEntry, PipelineStage,
  ReleaseStatus, SnitchFixReview, SnitchFixStart, SnitchItem, SnitchItemChanges, SnitchItemDraft, SnitchProject, SnitchProjectSummary,
  SnitchQaResult, SnitchRelease, SnitchStoreConfig,
} from '../../renderer/src/types';
import { waitForChildAuthority } from './detachedWindows';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type RecordSource = { name: string; source: string; modified: number; revision?: string; workerGeneration?: string };
type Mapping = Map<unknown, unknown>;

const strings = (value: unknown, fallback = '') => typeof value === 'string' && value.trim() ? value.trim() : fallback;
const timestamp = (value: unknown, fallback: string) => typeof value === 'string' && Number.isFinite(Date.parse(value)) ? value : fallback;
const limitNumber = (value?: string) => Math.max(0, Number.parseInt(value ?? '', 10) || 0);
const enumValue = <T extends string>(values: readonly T[], raw: unknown, fallback: T): T =>
  values.find(value => value === strings(raw).toLowerCase()) ?? fallback;
const statuses: ItemStatus[] = ['open', 'in_progress', 'resolved', 'closed'];
const values: ItemValue[] = ['critical', 'high', 'medium', 'low'];
const stages: PipelineStage[] = ['idle', 'queued', 'fixing', 'qa', 'verified', 'failed'];
const releaseStatuses: ReleaseStatus[] = ['draft', 'active', 'archived'];
const sections = new Map([
  ['## Steps to Reproduce', 'steps'],
  ['## Expected Behavior', 'expected'],
  ['## Actual Behavior', 'actual'],
] as const);

function authority(): Promise<string> {
  if (window.location.pathname === '/detached.html') return waitForChildAuthority();
  return waitForDesktopWindowAuthority('Open Antimatter desktop to read local Snitch records.');
}

function frontmatter(source: string): { fields: Map<string, string>; body: string[] } | null {
  const lines = source.replace(/^\uFEFF/, '').replaceAll('\r\n', '\n').split('\n');
  const end = lines.indexOf('---', 1);
  if (lines[0] !== '---' || end < 0) return null;
  const fields = new Map<string, string>();
  for (const line of lines.slice(1, end)) {
    const separator = line.indexOf(':');
    if (separator < 0) continue;
    const key = line.slice(0, separator).trim();
    const raw = line.slice(separator + 1).trim();
    const value = key === 'pipeline_next_fix' ? raw : raw.replace(/^"|"$/g, '').replace(/\\"/g, '"').replace(/\\\\/g, '\\');
    fields.set(key, value);
  }
  return { fields, body: lines.slice(end + 1) };
}

function qaPath(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  try {
    const evidence = JSON.parse(raw);
    return typeof evidence.path === 'string' && evidence.workspace && evidence.workspaceIdentity && evidence.fileRevision
      ? evidence.path : undefined;
  } catch {
    return undefined;
  }
}

function parseItem(document: RecordSource, kind: ItemKind, local = false): SnitchItem | null {
  const parsed = frontmatter(document.source);
  if (!parsed) return null;
  const { fields, body } = parsed;
  const id = fields.get('id') || document.name.slice(0, -3);
  if (!id || id === '.' || id === '..' || /[\\/\u0000]/.test(id)) return null;
  const parts = { description: [] as string[], steps: [] as string[], expected: [] as string[], actual: [] as string[] };
  let section: keyof typeof parts = 'description';
  for (const line of body) {
    const heading = sections.get(line.trim() as Parameters<typeof sections.get>[0]);
    if (heading) { section = heading; continue; }
    if (section === 'steps') {
      const step = line.replace(/^\s*(?:\d+[.)]\s+|[-*]\s+)/, '').trim();
      if (step) parts.steps.push(step);
    } else parts[section].push(line);
  }
  const created = timestamp(fields.get('created'), new Date(document.modified).toISOString());
  const held = local && fields.get('pipeline_next_held') === 'true';
  const claimed = held && /^[a-f0-9]{64}$/.test(fields.get('pipeline_next_receipt') ?? '');
  const active = claimed && Boolean(document.workerGeneration) && fields.get('pipeline_next_worker') === document.workerGeneration;
  return {
    kind, id,
    title: fields.get('title') || (kind === 'issue' ? 'Untitled issue' : 'Untitled request'),
    status: enumValue(statuses, fields.get('status'), 'open'),
    value: enumValue(values, fields.get(kind === 'issue' ? 'severity' : 'priority') ?? fields.get('severity'), 'medium'),
    created, updated: timestamp(fields.get('updated'), created),
    versionFound: fields.get('version_found') || null,
    versionFixed: fields.get('version_fixed') || null,
    releaseId: fields.get('release_id') || null,
    description: parts.description.join('\n').trim(),
    steps: parts.steps, expected: parts.expected.join('\n').trim(), actual: parts.actual.join('\n').trim(),
    revision: document.revision,
    locallyQueued: held,
    localRunActive: active,
    localRunInterrupted: claimed && !active,
    localQaPath: local ? qaPath(fields.get('pipeline_next_fix')) : undefined,
    pipeline: {
      stage: enumValue(stages, fields.get('pipeline'), 'idle'),
      attempt: limitNumber(fields.get('pipeline_attempt')),
      failures: limitNumber(fields.get('pipeline_failures')),
      updatedAt: fields.get('pipeline_updated') || null,
      note: fields.get('pipeline_note') || null,
    },
  };
}

function legacyReleaseId(version: string, name: string): string {
  let hash = 0x811c9dc5;
  for (const character of `${version}:${name}`) hash = Math.imul(hash ^ character.charCodeAt(0), 0x01000193);
  return `REL-${Math.abs(hash).toString(16).toUpperCase().padStart(8, '0')}`;
}

function releases(raw: unknown, items: readonly SnitchItem[], created: string): SnitchRelease[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((entry): entry is Mapping => entry instanceof Map).map(entry => {
    const version = strings(entry.get('version'), 'v0');
    const name = strings(entry.get('name'), 'Release');
    const id = strings(entry.get('id'), legacyReleaseId(version, name));
    return {
      id, version, name,
      date: strings(entry.get('date'), created.slice(0, 10)),
      status: enumValue(releaseStatuses, entry.get('status'), 'draft'),
      issueCount: items.filter(item => item.kind === 'issue' && item.releaseId === id).length,
      requestCount: items.filter(item => item.kind === 'request' && item.releaseId === id).length,
    };
  });
}

async function readProject(config: SnitchStoreConfig, document: RecordSource, token: string): Promise<SnitchProject | null> {
  const { parse } = await import('yaml');
  const fields = parse(document.source, { mapAsMap: true, maxAliasCount: 0, stringKeys: true }) as unknown;
  if (!(fields instanceof Map)) return null;
  const name = strings(fields.get('name'), document.name.replace(/\.ya?ml$/, ''));
  const created = timestamp(fields.get('created'), new Date(document.modified).toISOString());
  const issuesDir = strings(fields.get('issues_dir'), `${name}-issues`);
  const requestsDir = strings(fields.get('requests_dir'), `${name}-requests`);
  const [issues, requests] = await Promise.all([
    invoke<RecordSource[]>('snitch:item-documents', issuesDir, token),
    invoke<RecordSource[]>('snitch:item-documents', requestsDir, token),
  ]);
  const items = [...issues.map(item => parseItem(item, 'issue')), ...requests.map(item => parseItem(item, 'request'))]
    .filter((item): item is SnitchItem => item !== null)
    .sort((left, right) => left.created.localeCompare(right.created) || left.id.localeCompare(right.id));
  return {
    name, created, updated: timestamp(fields.get('updated'), created),
    path: `${config.root.replace(/\/$/, '')}/${document.name}`,
    version: strings(fields.get('version'), 'v0'),
    issuePrefix: strings(fields.get('issue_prefix'), 'BUG'),
    requestPrefix: strings(fields.get('request_prefix'), 'REQ'),
    repo: strings(fields.get('repo')) || null,
    issuesDir, requestsDir, releases: releases(fields.get('releases'), items, created), items,
  };
}

type Catalog = { config: SnitchStoreConfig; projects: SnitchProject[] };
let reading: Promise<Catalog> | undefined;
let cached: { snapshot: Catalog; until: number } | undefined;
const localProjectPath = 'antimatter:snitch-local';

async function localProject(token: string): Promise<SnitchProject> {
  const [issues, requests] = await Promise.all([
    invoke<RecordSource[]>('snitch:local-documents', 'issue', token),
    invoke<RecordSource[]>('snitch:local-documents', 'request', token),
  ]);
  const items = [...issues.map(item => parseItem(item, 'issue', true)), ...requests.map(item => parseItem(item, 'request', true))]
    .filter((item): item is SnitchItem => item !== null)
    .sort((left, right) => left.created.localeCompare(right.created) || left.id.localeCompare(right.id));
  return {
    name: 'Local Snitch',
    path: localProjectPath,
    local: true,
    created: items[0]?.created ?? '',
    updated: items[items.length - 1]?.updated ?? '',
    version: '',
    issuePrefix: 'BUG',
    requestPrefix: 'REQ',
    issuesDir: 'issues',
    requestsDir: 'requests',
    repo: null,
    releases: [],
    items,
  };
}

function writeFields(changes: SnitchItemChanges | SnitchItemDraft) {
  return { ...changes, steps: changes.steps?.join('\n') };
}

async function existingProjects(token: string): Promise<Catalog> {
  const [config, documents] = await Promise.all([
    invoke<SnitchStoreConfig>('snitch:config', token),
    invoke<RecordSource[]>('snitch:project-documents', token),
  ]);
  const projects: SnitchProject[] = [];
  for (const document of documents) {
    try {
      const item = await readProject(config, document, token);
      if (item) projects.push(item);
    } catch {
      // Each manifest is independent. One malformed project should not hide the others.
    }
  }
  projects.sort((left, right) => left.name.localeCompare(right.name));
  return { config, projects };
}

async function readCatalog(): Promise<Catalog> {
  const token = await authority();
  const [existing, local] = await Promise.allSettled([existingProjects(token), localProject(token)]);
  if (existing.status === 'rejected' && local.status === 'rejected') throw local.reason;
  const { config, projects } = existing.status === 'fulfilled'
    ? existing.value
    : { config: { root: '', custom: false, readOnly: true }, projects: [] };
  if (local.status === 'rejected') {
    return { config: { ...config, sourceError: 'Local Snitch could not open the private profile records.' }, projects };
  }
  return {
    config: existing.status === 'fulfilled' ? config : { ...config, sourceError: 'Existing Snitch projects could not be opened.' },
    projects: [...projects, local.value],
  };
}

function catalog(): Promise<Catalog> {
  if (reading) return reading;
  if (cached && cached.until > Date.now()) return Promise.resolve(cached.snapshot);
  const next = readCatalog().then(snapshot => {
    if (reading === next) cached = { snapshot, until: Date.now() + 500 };
    return snapshot;
  }).finally(() => { if (reading === next) reading = undefined; });
  reading = next;
  return next;
}

function invalidateCatalog() {
  reading = undefined;
  cached = undefined;
}

const active = (stage: PipelineStage) => stage === 'queued' || stage === 'fixing' || stage === 'qa';

export const snitchRecords = {
  async config(): Promise<SnitchStoreConfig> { return (await catalog()).config; },
  async projects(): Promise<SnitchProjectSummary[]> {
    return (await catalog()).projects.map(project => ({
      name: project.name, path: project.path, version: project.version, repo: project.repo,
      issuePrefix: project.issuePrefix, requestPrefix: project.requestPrefix,
      openItems: project.items.filter(item => item.status === 'open' || item.status === 'in_progress').length,
      totalItems: project.items.length,
      activeItems: project.items.filter(item => active(item.pipeline.stage)).length,
    }));
  },
  async project(path: string): Promise<SnitchProject> {
    const record = (await catalog()).projects.find(project => project.path === path);
    if (!record) throw new Error('This Snitch project is no longer available.');
    return record;
  },
  async addItem(path: string, kind: ItemKind, draft: SnitchItemDraft): Promise<SnitchProject> {
    if (path !== localProjectPath) throw new Error('Open Local Snitch to create an item.');
    const token = await authority();
    await invoke<string>('snitch:local-add', kind, writeFields(draft), token);
    invalidateCatalog();
    return localProject(token);
  },
  async updateItem(path: string, item: SnitchItem, changes: SnitchItemChanges = {}): Promise<SnitchProject> {
    if (path !== localProjectPath || !item.revision) throw new Error('Open a Local Snitch item to edit it.');
    const token = await authority();
    await invoke<string>('snitch:local-update', item.kind, item.id, item.revision, writeFields(changes), token);
    invalidateCatalog();
    return localProject(token);
  },
  async changeLocalQueue(path: string, item: SnitchItem, action: 'queue' | 'stop'): Promise<SnitchProject> {
    if (path !== localProjectPath || !item.revision) throw new Error('Open a Local Snitch item to change its queue state.');
    const token = await authority();
    await invoke<string>('snitch:local-pipeline', item.kind, item.id, item.revision, action, token);
    invalidateCatalog();
    return localProject(token);
  },
  async startLocalFix(request: SnitchFixStart): Promise<string> {
    try {
      return await invoke<string>('snitch:fix-start', request, await authority());
    } finally {
      invalidateCatalog();
    }
  },
  async pollLocalFix(receipt: string): Promise<SnitchFixReview | null> {
    try {
      return await invoke<SnitchFixReview | null>('snitch:fix-poll', receipt, await authority());
    } catch (error) {
      invalidateCatalog();
      throw error;
    }
  },
  async stopLocalFix(receipt: string): Promise<boolean> {
    try {
      return await invoke<boolean>('snitch:fix-stop', receipt, await authority());
    } finally {
      invalidateCatalog();
    }
  },
  async applyLocalFix(receipt: string, reviewId: string): Promise<{ advanced: boolean; complaint: string }> {
    try {
      return await invoke<{ advanced: boolean; complaint: string }>('snitch:fix-apply', receipt, reviewId, await authority());
    } finally {
      invalidateCatalog();
    }
  },
  async startLocalQa(request: Omit<SnitchFixStart, 'path'>): Promise<string> {
    try {
      return await invoke<string>('snitch:qa-start', request, await authority());
    } finally {
      invalidateCatalog();
    }
  },
  async pollLocalQa(receipt: string): Promise<SnitchQaResult | null> {
    try {
      const result = await invoke<SnitchQaResult | null>('snitch:qa-poll', receipt, await authority());
      if (result) invalidateCatalog();
      return result;
    } catch (error) {
      invalidateCatalog();
      throw error;
    }
  },
  async stopLocalQa(receipt: string): Promise<boolean> {
    try {
      return await invoke<boolean>('snitch:qa-stop', receipt, await authority());
    } finally {
      invalidateCatalog();
    }
  },
  async pipeline(): Promise<PipelineEntry[]> {
    return (await catalog()).projects.flatMap(project => project.items.filter(item => item.pipeline.stage !== 'idle').map(item => ({
      project: project.name, itemId: item.id, title: item.title, kind: item.kind, repo: project.repo,
      stage: item.pipeline.stage, attempt: item.pipeline.attempt, failures: item.pipeline.failures,
      note: item.pipeline.note, updatedAt: item.pipeline.updatedAt,
    })));
  },
};

export function observeSnitchRecords(callback: (event: { reason: string; at: number }) => void): () => void {
  const focused = () => {
    invalidateCatalog();
    callback({ reason: 'focus', at: Date.now() });
  };
  window.addEventListener('focus', focused);
  return () => window.removeEventListener('focus', focused);
}
