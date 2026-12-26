/**
 * Loading the plugins. Importing this module is what puts them in the registry, so the shell
 * imports it once and then only ever talks to the registry.
 */
import './agents/plugin';
import './builtin/sources';
import './goetic/plugin';
import './snitch/plugin';
import './terminal/plugin';
import './preview/plugin';
import './modelStudio/plugin';
import './nibEngine/plugin';
import './vitals/plugin';
import './codeReview/plugin';
import './inferencePlayground/plugin';
import './replyPad/plugin';
import './doom/plugin';

export { listPlugins, toolWindows, toolWindowsAt, findToolWindow, registerPlugin, getPluginRegistry, subscribePluginRegistry } from './registry';
export { PluginHostProvider, usePluginHost, usePluginPreference, usePluginRegistry } from './host';
export { PluginMenuBar, PluginToolbar } from './actionSurfaces';
export { revealToolWindow, useToolWindowLayout, type ToolWindowLayout } from './layout';
export { Dock, DropConsole, FloatingLayer, ToolStripe } from './ToolWindowHost';
export { WidgetBand, PromptSurface, honeycombRows } from './WidgetBand';
export { ShellProvider, useShell } from './shell';
export type {
  AntimatterPlugin,
  BandArrangement,
  BandSide,
  ModelSelectionRequest,
  ShellContextValue,
  PluginActionContext,
  PluginActionDef,
  PluginActivationHost,
  PluginMenuDef,
  PluginSettingsDef,
  PluginToolbarDef,
  PluginToolbarLocation,
  ToolWindowAnchor,
  ToolWindowDef,
} from './types';
export { BAND_ARRANGEMENTS, BAND_SIDES, isBandSide } from './types';
