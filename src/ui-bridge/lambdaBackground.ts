import {
  MAX_BACKGROUND_BYTES, NO_BACKGROUND, normalizeBackground, validateBackgroundPage,
  type BackgroundChoice, type LambdaBackgroundAPI,
} from '../api/lambdaBackground';
import { byteExportChunks } from './binaryExport';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

interface Stored {
  choice: BackgroundChoice;
  media: string;
  mime: string;
  bytes: number;
}
const formats = {
  image: ['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/avif'],
  video: ['video/mp4', 'video/webm', 'video/ogg'],
};

async function request<T>(action: string, payload: Record<string, unknown> = {}): Promise<T> {
  const owner = await waitForDesktopWindowAuthority('Open the Antimatter desktop window to set a background.');
  return invoke<T>('lambda-background:action', owner, { ...payload, action });
}

// Slider changes, StrictMode re-mounts and Settings can all request the same
// background. Preserve their order and keep one live URL per private media id.
let pending = Promise.resolve();
let active: { media: string; url: string } | undefined;
function serial<T>(operation: () => Promise<T>): Promise<T> {
  const task = pending.then(operation);
  pending = task.then(() => undefined, () => undefined);
  return task;
}

async function download({ bytes, mime, media }: Stored): Promise<Blob> {
  const receipt = await request<string>('download', { media });
  try {
    const parts: BlobPart[] = [];
    for (let offset = 0; offset < bytes;) {
      const binary = atob(await request<string>('chunk', { receipt, offset }));
      if (binary.length !== Math.min(589824, bytes - offset)) throw new Error('Incomplete background download.');
      const part = new Uint8Array(binary.length);
      for (let i = 0; i < part.length; ++i) part[i] = binary.charCodeAt(i);
      parts.push(part);
      offset += part.length;
    }
    return new Blob(parts, { type: mime });
  } catch (error) {
    await request('discard', { receipt }).catch(() => undefined);
    throw error;
  }
}

async function display(stored: Stored, selected?: File): Promise<BackgroundChoice> {
  const choice = normalizeBackground(stored.choice);
  if (choice.source === 'web') choice.url = validateBackgroundPage(choice.url);
  if (choice.source === 'image' || choice.source === 'video') {
    if (!formats[choice.source].includes(stored.mime) || !Number.isSafeInteger(stored.bytes)
      || stored.bytes < 12 || stored.bytes > MAX_BACKGROUND_BYTES || !/^[0-9a-f]{48}$/.test(stored.media)) {
      throw new Error('Choose the background file again.');
    }
    if (active?.media !== stored.media) {
      const blob = selected ?? await download(stored);
      const url = URL.createObjectURL(blob);
      if (active) URL.revokeObjectURL(active.url);
      active = { media: stored.media, url };
    }
    choice.url = active.url;
  } else if (active) {
    URL.revokeObjectURL(active.url);
    active = undefined;
  }
  return choice;
}

function pick(kind: 'image' | 'video'): Promise<File | null> {
  return new Promise(resolve => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = formats[kind].join(',');
    input.hidden = true;
    input.oncancel = input.onchange = () => {
      const file = input.files?.[0] ?? null;
      input.remove();
      resolve(file);
    };
    document.body.appendChild(input);
    input.click();
  });
}

async function upload(kind: 'image' | 'video', file: File) {
  if (!formats[kind].includes(file.type) || file.size < 12 || file.size > MAX_BACKGROUND_BYTES) {
    throw new Error('Choose a supported background file up to 512 MiB.');
  }
  const previous = await request<Stored>('get');
  const choice = normalizeBackground({ ...previous.choice, source: kind, url: 'local', name: file.name });
  const receipt = await request<string>('upload', { choice, mime: file.type, bytes: file.size });
  try {
    // Read a few chunks at a time, even for a full-size video.
    let offset = 0;
    while (offset < file.size) {
      const end = Math.min(file.size, offset + 196608 * 8);
      const bytes = new Uint8Array(await file.slice(offset, end).arrayBuffer());
      for (const data of byteExportChunks(bytes)) offset = await request<number>('chunk', { receipt, offset, data });
      if (offset !== end) throw new Error('Incomplete background upload.');
    }
    return display(await request<Stored>('finish', { receipt }), file);
  } catch (error) {
    await request('discard', { receipt }).catch(() => undefined);
    throw error;
  }
}

export const lambdaBackground: LambdaBackgroundAPI = {
  get: () => serial(async () => display(await request<Stored>('get'))),
  clear: () => serial(async () => display(await request<Stored>('set', { choice: NO_BACKGROUND }))),
  async choose(kind) {
    const file = await pick(kind);
    return file ? serial(() => upload(kind, file)) : null;
  },
  set: patch => serial(async () => {
    const { choice, media } = await request<Stored>('get');
    const source = patch.source ?? choice.source;
    if (source !== 'none' && source !== 'web' && (source !== choice.source || !media || patch.url !== undefined)) {
      throw new Error('Select the background through the file chooser.');
    }
    const url = source === 'web' ? validateBackgroundPage(patch.url ?? choice.url) : source === 'none' ? '' : 'local';
    const next = normalizeBackground({ ...choice, ...patch, source, url });
    return display(await request<Stored>('set', { choice: next, media }));
  }),
};
