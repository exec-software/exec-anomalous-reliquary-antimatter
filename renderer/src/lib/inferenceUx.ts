const BUNDLED_BEHOLDD_PORT = '6768';
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]', '::1']);

interface SourceDescriptor {
  id?: string;
  baseUrl: string;
  kind?: string;
}

function loopbackHttpUrl(address: string): URL | undefined {
  try {
    const url = new URL(address);
    if (url.protocol === 'http:' && LOOPBACK_HOSTS.has(url.hostname.toLowerCase())) return url;
  } catch {
    return undefined;
  }
}

export function isLocalBeholddSource(source: SourceDescriptor): boolean {
  return source.kind === 'beholdd' && !!loopbackHttpUrl(source.baseUrl);
}

/** The managed native endpoint may serve CPU or qualified HAG models.
 * Older sources may omit kind; an explicitly different kind or external identity is excluded.
 * The endpoint alone never proves which device executes a particular model.
 */
export function isBundledNativeSource(source: SourceDescriptor): boolean {
  // First-run discovery gives a listener Antimatter did not spawn this stable id. Its hardware
  // and lifecycle are unknown, even though it happens to occupy the bundled server's port.
  if (source.id === 'local-beholdd-external') return false;
  if (source.kind && source.kind !== 'beholdd') return false;

  return loopbackHttpUrl(source.baseUrl)?.port === BUNDLED_BEHOLDD_PORT;
}

export const sourcePickerLabel = (source: SourceDescriptor & { name: string }): string =>
  isBundledNativeSource(source) ? `${source.name} — native` : source.name;
