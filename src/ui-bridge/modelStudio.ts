import {
  applyModelEdits, emptyModelDocument, isModelAssetId, MESH_FORMATS, MODEL_DOCUMENT_BYTES, MODEL_MESH_BYTES,
  MODEL_TEXTURE_BYTES, newMesh, SLOT_COLOR_SPACE, TEXTURE_SLOTS, validateModelDocument,
  type MeshFormat, type ModelCreateOptions, type ModelDocument, type ModelDocumentSummary,
  type ModelDocumentView, type ModelEdit, type TextureSlot,
} from '../api/modelStudio';
import { validateModelProfile, type ModelGenerationState } from '../api/modelGeneration';
import { idleProgress, planStack, type InstallProgress, type StackReport } from '../api/modelStack';
import { byteExportChunks } from './binaryExport';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { emitModelStudioChanged, invoke, subscribe } from './transport';

async function request<T>(action: string, payload: Record<string, unknown> = {}): Promise<T> {
  const owner = await waitForDesktopWindowAuthority('Open the Antimatter desktop window to use 3D Studio.');
  return invoke<T>('model-studio:action', owner, { ...payload, action });
}

let selecting = Promise.resolve();
function select(id: string | null, previous?: string, panel = false) {
  const requestSelection = selecting.then(() => request<boolean>('select', { id: id ?? '', previous, panel }));
  selecting = requestSelection.then(() => undefined, () => undefined);
  return requestSelection;
}
const list = async () => (await request<ModelDocumentSummary[]>('list')).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
const checked = (view: ModelDocumentView): ModelDocumentView => ({ ...view, document: validateModelDocument(view.document) });

async function read(id: string, revision?: number) {
  const view = checked(await request<ModelDocumentView>('read', { id }));
  if (revision !== undefined && view.document.revision !== revision) throw new Error('The model changed. Reopen it and try again.');
  return view;
}

// Keep just one bounded transfer live on the queue. Viewport loaders can request
// several textures at once, and a large import must not invalidate those reads.
let transferring = Promise.resolve();
function serial<T>(operation: () => Promise<T>): Promise<T> {
  const task = transferring.then(operation);
  transferring = task.then(() => undefined, () => undefined);
  return task;
}

type Receipt = { receipt: string; bytes: number };
function upload<T>(operation: string, id: string, revision: number, bytes: Uint8Array, suffix = '') {
  return serial(async () => {
    const { receipt } = await request<Receipt>('begin', { operation, id, revision, suffix, bytes: bytes.length });
    try {
      let offset = 0;
      for (const data of byteExportChunks(bytes)) offset = await request<number>('chunk', { receipt, offset, data });
      if (offset !== bytes.length) throw new Error('The 3D transfer was incomplete.');
      return await request<T>('finish', { receipt });
    } catch (error) {
      await request('discard', { receipt }).catch(() => undefined);
      throw error;
    }
  });
}

async function write(operation: 'create' | 'commit', draft: ModelDocument, revision: number) {
  const document = validateModelDocument(draft);
  const bytes = new TextEncoder().encode(JSON.stringify(document));
  if (bytes.length > MODEL_DOCUMENT_BYTES) throw new Error('Model documents can contain up to 4 MiB of metadata.');
  const view = checked(bytes.length > 900 * 1024
    ? await upload<ModelDocumentView>(operation, document.id, revision, bytes)
    : await request<ModelDocumentView>(operation, { id: document.id, revision, document }));
  emitModelStudioChanged(document.id);
  return view;
}

async function edit(id: string, revision: number, edits: readonly ModelEdit[]) {
  const { document } = await read(id, revision);
  // The panel's Unlock button is a separate transaction. Tool edits still
  // pass through Matrix's lock check, and no other edit can ride along.
  const [first] = edits;
  if (edits.length === 1 && first?.op === 'update-mesh' &&
      first.patch?.locked === false && Object.keys(first.patch).length === 1) {
    const mesh = document.meshes.find(item => item.id === first.meshId);
    if (mesh?.locked) {
      const meshes = document.meshes.map(item => item === mesh ? { ...item, locked: false } : item);
      return write('commit', { ...document, meshes }, revision);
    }
  }
  return write('commit', applyModelEdits(document, edits), revision);
}

async function history(action: 'undo' | 'redo', id: string, revision: number) {
  const view = checked(await request<ModelDocumentView>(action, { id, revision }));
  emitModelStudioChanged(id);
  return view;
}

function choose(accept: string) {
  return new Promise<File | null>((resolve) => {
    const picker = document.createElement('input');
    picker.type = 'file';
    picker.accept = accept;
    picker.hidden = true;
    const finish = () => { picker.remove(); resolve(picker.files?.[0] ?? null); };
    picker.onchange = picker.oncancel = finish;
    document.body.appendChild(picker);
    picker.click();
  });
}

async function importProject() {
  const file = await choose('.antimodel');
  if (!file) return null;
  if (file.size > 16 * 1024 * 1024) throw new Error('Choose a model project up to 16 MiB.');
  const parsed = JSON.parse(await file.text());
  if (parsed?.format !== 'antimatter-model' || parsed.version !== 1) throw new Error('Choose an Antimatter model project.');
  const incoming = validateModelDocument(parsed.document);
  // The portable format deliberately excludes geometry and image data.
  return write('create', {
    ...incoming, id: 'model-' + crypto.randomUUID(), revision: 0, meshes: [], textures: [],
    notes: incoming.notes.map(note => ({ ...note, anchor: note.anchor?.point ? { meshId: null, point: note.anchor.point } : null })),
    materials: incoming.materials.map(material => ({ ...material, maps: {} })),
  }, 0);
}

async function readAsset(id: string, assetId: string) {
  if (!isModelAssetId(assetId)) throw new Error('Invalid model asset id.');
  const extension = assetId.slice(assetId.lastIndexOf('.') + 1);
  const limit = ['png', 'jpg'].includes(extension) ? MODEL_TEXTURE_BYTES : MODEL_MESH_BYTES;
  return serial(async () => {
    const { receipt, bytes } = await request<Receipt>('begin', { operation: 'download', id, assetId });
    try {
      if (!Number.isSafeInteger(bytes) || bytes < 16 || bytes > limit) throw new Error('Invalid model asset size.');
      const result = new Uint8Array(bytes);
      for (let offset = 0; offset < bytes;) {
        const binary = atob(await request<string>('chunk', { receipt, offset }));
        if (binary.length !== Math.min(589824, bytes - offset)) throw new Error('Incomplete 3D asset transfer.');
        for (let i = 0; i < binary.length; ++i) result[offset++] = binary.charCodeAt(i);
      }
      return { bytes: result, extension };
    } catch (error) {
      await request('discard', { receipt }).catch(() => undefined);
      throw error;
    }
  });
}

async function importMeshBytes(id: string, revision: number, mesh: { bytes: Uint8Array; format: MeshFormat; name?: string }) {
  if (!(mesh?.bytes instanceof Uint8Array) || mesh.bytes.length > MODEL_MESH_BYTES || !MESH_FORMATS.includes(mesh.format)) {
    throw new Error('Choose a supported mesh up to 192 MiB.');
  }
  const { document } = await read(id, revision);
  const { loadGeometry, disposeObject } = await import('../../renderer/src/plugins/modelStudio/geometry');
  const url = URL.createObjectURL(new Blob([new Uint8Array(mesh.bytes)]));
  const geometry = await loadGeometry(url, mesh.format).finally(() => URL.revokeObjectURL(url));
  const { stats } = geometry;
  disposeObject(geometry.object);
  const asset = await upload<string>('asset', id, revision, mesh.bytes, mesh.format);
  const item = newMesh('mesh-' + crypto.randomUUID(), (mesh.name || 'Mesh').slice(0, 120), mesh.format, asset, stats);
  item.materialId = document.materials[0]?.id ?? null;
  return write('commit', applyModelEdits(document, [{ op: 'add-mesh', mesh: item }]), revision);
}

async function importMesh(id: string, revision: number) {
  const file = await choose('.glb,.gltf,.obj,.stl,.ply');
  if (!file) return null;
  const format = MESH_FORMATS.find(f => file.name.toLowerCase().endsWith('.' + f));
  if (!format || file.size > MODEL_MESH_BYTES) throw new Error('Choose a supported mesh up to 192 MiB.');
  return importMeshBytes(id, revision, { bytes: new Uint8Array(await file.arrayBuffer()), format, name: file.name });
}

async function importTexture(id: string, revision: number, slot: TextureSlot) {
  if (!TEXTURE_SLOTS.includes(slot)) throw new Error('Choose a texture channel.');
  const file = await choose('.png,.jpg,.jpeg');
  if (!file) return null;
  if (file.size > MODEL_TEXTURE_BYTES) throw new Error('Choose a PNG or JPEG texture up to 64 MiB.');
  const { document } = await read(id, revision);
  const bytes = new Uint8Array(await file.arrayBuffer());
  const suffix = bytes[0] === 137 ? 'png' : 'jpg';
  const assetId = await upload<string>('asset', id, revision, bytes, suffix);
  const image = await createImageBitmap(file);
  const { width, height } = image;
  image.close();
  return write('commit', applyModelEdits(document, [{ op: 'add-texture', texture: {
    id: 'texture-' + crypto.randomUUID(), name: file.name.slice(0, 120), slot,
    assetId, width, height, colorSpace: SLOT_COLOR_SPACE[slot], source: null,
  } }]), revision);
}

async function save(id: string, meshId?: string) {
  const { document } = await read(id);
  const receipt = await request<string>('export', { id, revision: document.revision, meshId });
  const until = Date.now() + 300000;
  while (Date.now() < until) {
    const result = await request<boolean | null>('export-poll', { receipt });
    if (result !== null) return result;
    await new Promise(resolve => setTimeout(resolve, 150));
  }
  throw new Error('The 3D export dialog expired.');
}

async function stackReport(): Promise<StackReport> {
  const report = await request<Omit<StackReport, 'checkedAt'>>('stack');
  return { ...report, checkedAt: new Date().toISOString() };
}

const generationState = () => request<ModelGenerationState>('generation');
const listeners = new Set<(state: ModelGenerationState) => void>();
export const modelStudio = {
  list, read, edit, select, importMesh, importMeshBytes, importTexture, readAsset, importProject,
  create: (options: ModelCreateOptions = {}) => write('create', emptyModelDocument('model-' + crypto.randomUUID(), options), 0),
  undo: (id: string, revision: number) => history('undo', id, revision),
  redo: (id: string, revision: number) => history('redo', id, revision),
  async remove(id: string) {
    const { document } = await read(id);
    const remaining = await request<ModelDocumentSummary[]>('remove', { id, revision: document.revision });
    emitModelStudioChanged(null);
    return remaining.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  },
  exportProject: (id: string) => save(id),
  exportMesh: (id: string, meshId: string) => save(id, meshId),
  stackReport,
  stackPlan: async (includeTextures = true) => planStack(await stackReport(), { includeTextures }),
  stackProgress: async () => idleProgress(),
  stackInstall: async () => { throw new Error('The local 3D stack installer is unavailable in this build.'); },
  stackCancel: async () => { throw new Error('No 3D stack installation is running.'); },
  stackRemove: async () => { throw new Error('There is no 3D stack managed by this build to remove.'); },
  generationState,
  async configureGeneration(profile: unknown) {
    const state = await request<ModelGenerationState>('configure', { profile: validateModelProfile(profile) });
    for (const callback of listeners) callback(state);
    return state;
  },
  generate: async () => { throw new Error((await generationState()).blocked ?? '3D generation is unavailable.'); },
  cancelGeneration: async () => { throw new Error('There is no active 3D generation job.'); },
  onChanged: (callback: (event: { documentId: string | null }) => void) => subscribe('model-studio:changed', callback),
  onStackProgress: (callback: (progress: InstallProgress) => void) => subscribe('model-studio:stack-progress', callback),
  onGenerationChanged(callback: (state: ModelGenerationState) => void) {
    listeners.add(callback);
    return () => { listeners.delete(callback); };
  },
};
