import {
  CHAT_IMAGE_PREVIEW, CHAT_IMAGE_THUMBNAIL, MAX_CHAT_IMAGE_BYTES, MAX_CHAT_IMAGE_EDGE,
  type ChatAttachmentsAPI, type ChatImageAttachment,
} from '../api/chatAttachments';
import { waitForDesktopWindowAuthority } from './desktopWindow';
import { fitRaster } from './previewImage';
import { blobDataUrl, requestBridge } from './transport';

const windowPrompt = 'Open the Antimatter desktop window to use chat images.';

async function writeImage<T>(operation: 'inspect' | 'save', image: Blob, owner: string): Promise<T> {
  const response = await fetch('/api/chat-image', {
    method: 'POST',
    mode: 'same-origin',
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-Antimatter-Window': owner,
      'X-Antimatter-Operation': operation,
    },
    body: image,
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || result?.ok !== true) {
    throw new Error(result?.error || 'The screenshot could not be attached.');
  }
  return result.result as T;
}

async function readImage(channel: typeof CHAT_IMAGE_THUMBNAIL | typeof CHAT_IMAGE_PREVIEW, assetId: string): Promise<Blob> {
  const owner = await waitForDesktopWindowAuthority(windowPrompt);
  const response = await requestBridge(channel, [assetId, owner], 'image/png, application/json');
  if (!response.ok || response.headers.get('Content-Type') !== 'image/png') {
    throw new Error('The screenshot attachment is unavailable.');
  }
  const source = await response.blob();
  if (!source.size || source.size > MAX_CHAT_IMAGE_BYTES) throw new Error('The screenshot attachment is unavailable.');
  return source;
}

export const chatAttachments: ChatAttachmentsAPI = {
  async addImage({ name, bytes }) {
    if (!bytes.length || bytes.length > MAX_CHAT_IMAGE_BYTES) throw new Error('Choose a PNG or JPEG image up to 16 MiB.');
    const owner = await waitForDesktopWindowAuthority(windowPrompt);
    const contents = new Uint8Array(bytes);
    // Check dimensions and format before asking WebKit to decode an untrusted image.
    const mime = await writeImage<string>('inspect', new Blob([contents]), owner);
    const { image } = await fitRaster(new Blob([contents], { type: mime }), MAX_CHAT_IMAGE_EDGE);
    const stored = await writeImage<Omit<ChatImageAttachment, 'name'>>('save', image, owner);
    const original = name.split(/[\\/]/).pop() ?? '';
    const stem = original.replace(/\.(?:png|jpe?g)$/i, '').replace(/[\x00-\x1f\x7f]/g, '').trim().slice(0, 140);
    return { ...stored, name: `${stem || 'Clipboard screenshot'}.png` };
  },
  async imageThumbnail(assetId) {
    const { image } = await fitRaster(await readImage(CHAT_IMAGE_THUMBNAIL, assetId), 180);
    return blobDataUrl(image);
  },
  async imagePreview(assetId, inline = false) {
    const source = await readImage(CHAT_IMAGE_PREVIEW, assetId);
    const { image, width, height } = await fitRaster(source, inline ? 900 : MAX_CHAT_IMAGE_EDGE);
    return { dataUrl: await blobDataUrl(image), width, height, bytes: source.size };
  },
};
