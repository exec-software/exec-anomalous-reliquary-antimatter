import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

type AboutSurface = Window & { readonly __antimatterAboutAuthority?: string };

function aboutAuthority(): string | undefined {
  return (window as AboutSurface).__antimatterAboutAuthority ?? desktopWindowAuthority();
}

export function openAboutWindow(): Promise<boolean> {
  const authority = desktopWindowAuthority();
  if (authority) return invoke('about:open', authority);
  const popup = window.open('/about.html', 'antimatter-about', 'popup,width=600,height=500');
  if (!popup) {
    window.location.assign('/about.html');
  } else {
    popup.opener = null;
    popup.focus();
  }
  return Promise.resolve(true);
}

export function closeAboutWindow(): Promise<boolean> {
  const authority = aboutAuthority();
  if (authority) return invoke('about:close', authority);
  if (window.location.pathname !== '/about.html') return Promise.resolve(false);
  window.close();
  if (!window.closed) window.location.replace('/');
  return Promise.resolve(true);
}

export function openAboutSupport(): Promise<void> {
  const authority = aboutAuthority();
  return invoke('about:support', ...(authority ? [authority] : []));
}
