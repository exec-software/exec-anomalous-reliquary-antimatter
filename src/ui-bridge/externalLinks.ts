import { showToast } from '../../renderer/src/toasts';
import { desktopWindowAuthority } from './desktopWindow';
import { invoke } from './transport';

function openExternalLink(event: MouseEvent): void {
  if (!event.isTrusted || event.defaultPrevented || window.top !== window) return;
  if ((event.type === 'click' && event.button !== 0) || (event.type === 'auxclick' && event.button !== 1)) return;
  const authority = desktopWindowAuthority();
  if (!authority) return;
  const target = event.target instanceof Element ? event.target : null;
  const link = target?.closest<HTMLAnchorElement>('a[href][target]');
  if (!link || link.target.toLowerCase() !== '_blank' || link.hasAttribute('download')) return;

  let address: URL;
  try { address = new URL(link.href, window.location.href); }
  catch { return; }
  if (!['http:', 'https:', 'mailto:'].includes(address.protocol) || address.origin === window.location.origin) return;
  event.preventDefault();
  void invoke('desktop:open-external', address.href, authority).catch(() => {
    showToast({ tone: 'danger', title: 'Could not open link', key: 'desktop-external-link' });
  });
}

window.addEventListener('click', openExternalLink);
window.addEventListener('auxclick', openExternalLink);
