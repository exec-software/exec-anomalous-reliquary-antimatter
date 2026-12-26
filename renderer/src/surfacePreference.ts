import { restoreLayout, flushLayout } from '../../lambda/ui/storage';
import type { Surface } from './Splash';
import { desktopWindowAuthority, waitForDesktopWindowAuthority } from '../../src/ui-bridge/desktopWindow';
import { invoke } from '../../src/ui-bridge/transport';

export async function readSurface(): Promise<Surface> {
  let timer: number | undefined;
  try {
    const choice = await Promise.race([
      invoke<unknown>('surface:get'),
      new Promise<null>((resolve) => { timer = window.setTimeout(() => resolve(null), 2000); }),
    ]);
    return choice === 'lambda' ? 'lambda' : 'legacy';
  } catch {
    return 'legacy';
  } finally {
    window.clearTimeout(timer);
  }
}

let show: ((surface: Surface) => void) | undefined;

export function onSurfaceChange(listener: (surface: Surface) => void) {
  show = listener;
  return () => { if (show === listener) show = undefined; };
}

export async function switchSurface(surface: Surface) {
  if (!show) throw new Error('The desktop is starting.');
  await flushLayout();
  if (surface === 'lambda') await restoreLayout();
  // Only a standalone browser uses the compatibility route. A pending or
  // refused WebView binding must never fall back to an unauthenticated retry.
  const desktop = desktopWindowAuthority() !== undefined ||
    (window as Window & { webkit?: { messageHandlers?: { nilwebview?: unknown } } }).webkit?.messageHandlers?.nilwebview;
  const saved = desktop
    ? await invoke<unknown>('co.antimatter.next.settings:select-interface', await waitForDesktopWindowAuthority(), { surface })
    : await invoke<unknown>('surface:set', surface);
  if (saved !== surface) throw new Error('The desktop preference could not be saved.');
  const url = new URL(window.location.href);
  url.searchParams.delete('surface');
  window.history.replaceState(window.history.state, '', url);
  show(surface);
}
