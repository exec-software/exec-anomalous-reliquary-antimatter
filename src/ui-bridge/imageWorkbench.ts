import { applyImageEdits, emptyImageDocument, validateImageDocument, type ImageDocumentView, type ImageEditorAPI } from '../api/imageEditor';
import { parseAblationReport, type AblationLoadedReport } from '../api/ablationStudio';
import { BUILT_IN_UNIVERSES } from '../api/universeCatalog';
import { emptyLayout, normalizeLayout, type UniverseLayoutPatch, type UniverseView } from '../api/universes';
import { resolveEntitlement, type Entitlement } from '../api/universeLicences';
import { blobDataUrl, invoke, requestBridge, subscribe } from './transport';
import { desktopWindowAuthority } from './desktopWindow';
import { readAudioLayout } from './audioWorkbench';
import { readMovieLayout } from './movieWorkbench';
import { base64ExportChunks, saveBinaryExport } from './binaryExport';

const documentView = async (id: string) => {
  const result = await invoke<Awaited<ReturnType<ImageEditorAPI['read']>>>('image-editor:read', id);
  return { ...result, document: validateImageDocument(result.document) };
};

function requireImageWindow(): string {
  const owner = desktopWindowAuthority();
  if (!owner) throw new Error('Open the Antimatter desktop window to use image files.');
  return owner;
}

async function waitForImagePicker<T extends { done: boolean }>(
  channel: string, owner: string, receipt: string,
): Promise<T> {
  const until = Date.now() + 300_000;
  while (Date.now() < until) {
    const reply = await invoke<T>(channel, owner, receipt);
    if (reply.done) return reply;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
  }
  throw new Error('The image file chooser expired.');
}

async function chooseRaster(documentId: string, revision: number) {
  const owner = requireImageWindow();
  const receipt = await invoke<string>('image-editor:raster-begin', owner, documentId, revision);
  const { view } = await waitForImagePicker<{ done: boolean; view: ImageDocumentView | null }>(
    'image-editor:raster-poll', owner, receipt);
  return view;
}

async function importProject() {
  const owner = requireImageWindow();
  const receipt = await invoke<string>('image-editor:project-open', owner);
  const { view } = await waitForImagePicker<{ done: boolean; view: ImageDocumentView | null }>(
    'image-editor:project-poll', owner, receipt);
  return view;
}

async function exportProject(id: string) {
  const owner = requireImageWindow();
  const { document } = await documentView(id);
  const receipt = await invoke<string>('image-editor:project-save', owner, id, document.revision);
  const { saved } = await waitForImagePicker<{ done: boolean; saved: boolean }>(
    'image-editor:project-poll', owner, receipt);
  return saved;
}

async function readAsset(documentId: string, assetId: string): Promise<string> {
  const response = await requestBridge('image-editor:raster-read', [requireImageWindow(), documentId, assetId], 'image/png, image/jpeg');
  const mime = response.headers.get('Content-Type')?.split(';', 1)[0];
  if (!response.ok || (mime !== 'image/png' && mime !== 'image/jpeg')) {
    const data = await response.json().catch(() => null) as { error?: string } | null;
    throw new Error(data?.error || 'Could not read the selected image layer.');
  }
  return blobDataUrl(await response.blob());
}

async function exportPng(title: string, dataUrl: string): Promise<boolean> {
  const owner = requireImageWindow();
  const prefix = 'data:image/png;base64,';
  if (!dataUrl.startsWith(prefix)) throw new Error('The canvas could not be encoded as a PNG.');
  const encoded = dataUrl.slice(prefix.length);
  const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0;
  const bytes = encoded.length * 3 / 4 - padding;
  return saveBinaryExport('image-editor:export-png', owner, [title], bytes, base64ExportChunks(encoded));
}

export const imageWorkbench: ImageEditorAPI = {
  list: async () => {
    const items = await invoke<Awaited<ReturnType<ImageEditorAPI['list']>>>('image-editor:list');
    return items.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
  },
  create: (options) => {
    const id = crypto.randomUUID();
    return invoke('image-editor:create', id, emptyImageDocument(id, options));
  },
  read: documentView,
  edit: async (id, revision, edits) => {
    const { document } = await documentView(id);
    if (document.revision !== revision) throw new Error('The image changed. Reopen it before editing.');
    return invoke('image-editor:commit', id, revision, applyImageEdits(document, edits));
  },
  undo: (id, revision) => invoke('image-editor:undo', id, revision),
  redo: (id, revision) => invoke('image-editor:redo', id, revision),
  remove: (id) => invoke('image-editor:remove', id),
  importRaster: (id, revision, image) => invoke('image-editor:importRaster', id, revision, image),
  readAsset,
  importDocument: (json) => invoke('image-editor:importDocument', json),
  exportDocument: (id) => invoke('image-editor:exportDocument', id),
  chooseRaster,
  importProject,
  exportProject,
  exportPng,
  onChanged: (callback) => subscribe('image-editor:changed', callback),
};

export async function installedUniverses(): Promise<UniverseView[]> {
  const owner = desktopWindowAuthority();
  const [imageLayout, audioLayout, movieLayout, expansions] = await Promise.all([
    invoke('image-editor:layout').then((layout) => normalizeLayout(layout, 'image')),
    owner ? readAudioLayout() : Promise.resolve(null),
    owner ? readMovieLayout().catch(() => emptyLayout('movie')) : Promise.resolve(null),
    owner ? invoke<UniverseView[]>('universes:expansions', owner).catch(() => []) : Promise.resolve([]),
  ]);
  const layouts = new Map([['image', imageLayout], ['audio', audioLayout], ['movie', movieLayout]]);
  if (owner) layouts.set('heretic-ablation', emptyLayout('heretic-ablation'));
  const builtIns: UniverseView[] = BUILT_IN_UNIVERSES.filter(({ id }) => id === 'code' || layouts.get(id)).map((manifest) => ({
    manifest,
    layout: layouts.get(manifest.id) ?? emptyLayout(manifest.id),
    entitlement: resolveEntitlement(manifest.id, manifest.entitlement, null, () => false),
    root: null,
  }));
  return [...builtIns, ...expansions.map((entry) => ({
    ...entry,
    layout: normalizeLayout(entry.layout, entry.manifest.id),
  }))];
}

function requireUniverseWindow(): string {
  const owner = desktopWindowAuthority();
  if (!owner) throw new Error('Universes require the trusted Antimatter window.');
  return owner;
}

export async function chooseAblationReport(): Promise<AblationLoadedReport | null> {
  const owner = requireUniverseWindow();
  const receipt = await invoke<string>('universes:choose-ablation-report', owner);
  type Pick = { done: boolean; selected?: { text: string; provenance: AblationLoadedReport['provenance'] } | null };
  for (;;) {
    const { done, selected } = await invoke<Pick>('universes:poll-ablation-report', owner, receipt);
    if (done) return selected ? { report: parseAblationReport(selected.text), provenance: selected.provenance } : null;
    await new Promise((resolve) => window.setTimeout(resolve, 180));
  }
}

export async function installUniverseLicence(text: string): Promise<Entitlement> {
  return invoke('universes:installLicence', requireUniverseWindow(), text);
}

export async function removeUniverseLicence(id: string): Promise<Entitlement> {
  return invoke('universes:removeLicence', requireUniverseWindow(), id);
}

export async function saveWorkbenchLayout(id: string, patch: UniverseLayoutPatch) {
  if (id === 'audio') return readAudioLayout(patch);
  if (id === 'movie') return readMovieLayout(patch);
  if (id === 'image') return normalizeLayout(await invoke('image-editor:layout', patch), id);
  if (id === 'code') throw new Error('Choose a workbench with an editable layout.');
  return normalizeLayout(await invoke('universes:expansionLayout', requireUniverseWindow(), id, patch), id);
}
