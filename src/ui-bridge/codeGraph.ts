import type { CodeGraphSettings } from '../main/developerSettings';
import { invoke } from './transport';

export const codeGraph = {
  settings: () => invoke<CodeGraphSettings>('code-graph:settings'),
  setEnabled: (enabled: boolean) => invoke<CodeGraphSettings>('code-graph:set-enabled', enabled),
};
