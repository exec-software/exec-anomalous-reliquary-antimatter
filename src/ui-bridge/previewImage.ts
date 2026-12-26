import type { PreviewImage } from '../../renderer/src/types';
import { desktopWindowAuthority } from './desktopWindow';
import { blobDataUrl, BridgeError, requestBridge } from './transport';

const channel = 'preview:image';
const maximumImageBytes = 64 * 1024 * 1024;
const maximumRenderedBytes = 24 * 1024 * 1024;
const maximumEdge = 16_384;
const maximumPixels = 40_000_000;

function imageAuthority(): Promise<string> {
  const ready = desktopWindowAuthority();
  if (ready) return Promise.resolve(ready);
  return new Promise((resolve, reject) => {
    const eventName = 'antimatter:desktop-window-ready';
    const controller = new AbortController();
    const deadline = window.setTimeout(() => {
      controller.abort();
      reject(new Error('Image Preview is available from the trusted Antimatter window.'));
    }, 3000);
    window.addEventListener(eventName, () => {
      const token = desktopWindowAuthority();
      if (!token) return;
      window.clearTimeout(deadline);
      controller.abort();
      resolve(token);
    }, { signal: controller.signal });
  });
}

export async function previewImage(path: string, workspace: string | undefined, inline = false): Promise<PreviewImage> {
  const token = await imageAuthority();
  const response = await requestBridge(channel, [{ path, workspace }, token], 'image/png, image/jpeg, application/json');
  const mime = response.headers.get('Content-Type');
  if (!response.ok || (mime !== 'image/png' && mime !== 'image/jpeg')) {
    const failure = await response.json().catch(() => null);
    const detail = typeof failure?.error === 'string' ? failure.error : 'The workspace image could not be read.';
    throw new BridgeError(channel, response.status, detail);
  }

  const source = await response.blob();
  if (source.size === 0 || source.size > maximumImageBytes) throw new Error('The image exceeds the preview size limit.');
  const { image, width, height } = await fitRaster(source, inline ? 900 : 1920);
  return { dataUrl: await blobDataUrl(image), width, height, bytes: source.size };
}

export async function fitRaster(source: Blob, longEdge: number): Promise<{ image: Blob; width: number; height: number }> {
  const bitmap = await createImageBitmap(source);
  try {
    const { width, height } = bitmap;
    const longest = Math.max(width, height);
    if (!width || !height || longest > maximumEdge || width * height > maximumPixels) {
      throw new Error('The image exceeds the preview dimensions or pixel limit.');
    }
    const scale = Math.min(1, longEdge / longest);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    const context = canvas.getContext('2d');
    if (!context) throw new Error('The image could not be drawn.');
    context.imageSmoothingQuality = 'high';
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const rendered = await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(blob => {
        if (blob?.type === 'image/png') resolve(blob);
        else reject(new Error('The image could not be encoded as PNG.'));
      }, 'image/png');
    });
    if (rendered.size > maximumRenderedBytes) throw new Error('The rendered image exceeds the preview size limit.');
    return { image: rendered, width, height };
  } finally {
    bitmap.close();
  }
}
