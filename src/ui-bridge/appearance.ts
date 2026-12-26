import { normalizeAppearance, resolveTheme, type AppearanceAPI, type AppearanceSettings } from '../api/appearance';
import { themeVariables } from '../../renderer/src/theme';
import { invoke, subscribe } from './transport';

const appearanceCache = 'antimatter.appearance.confirmed';

function readCachedAppearance(): AppearanceSettings {
  try { return normalizeAppearance(JSON.parse(localStorage.getItem(appearanceCache) ?? 'null')); }
  catch { return normalizeAppearance(null); }
}

function rememberAppearance(value: unknown): AppearanceSettings {
  const settings = normalizeAppearance(value);
  try { localStorage.setItem(appearanceCache, JSON.stringify(settings)); } catch { /* Storage can be disabled. */ }
  return settings;
}

/**
 * An author-origin first-paint fallback, inserted before the entry page renders.
 * `html:root` beats the stylesheet's default `:root`; live inline root styles still win. Only
 * variables and color-scheme are set, preserving the companion window's transparent background.
 */
function bootstrapAppearance(settings: AppearanceSettings): void {
  const now = new Date();
  const declarations = Object.entries(themeVariables(settings, now)).map(([name, color]) => `${name}:${color};`).join('');
  const style = document.createElement('style');
  style.textContent = `html:root{${declarations}color-scheme:${resolveTheme(settings, now)};}`;
  document.head.append(style);
}

export function createAppearanceBridge(): AppearanceAPI {
  const initial = readCachedAppearance();
  bootstrapAppearance(initial);
  let changes = 0;
  const accept = (value: unknown) => {
    changes++;
    return rememberAppearance(value);
  };
  return {
    initial,
    get: async () => {
      const before = changes;
      const result = await invoke('appearance:get');
      return before === changes ? rememberAppearance(result) : normalizeAppearance(result);
    },
    update: (patch) => invoke('appearance:update', patch).then(accept),
    onChanged: (callback) => subscribe('appearance:changed', (result) => callback(accept(result))),
  };
}
