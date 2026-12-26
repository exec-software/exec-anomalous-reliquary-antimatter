import { restoreLayout } from '../../lambda/ui/storage';
import '../../src/ui-bridge/main';
import '../../src/ui-bridge/externalLinks';
import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { initializeAppearance } from './appearance';
import { initializeDesktopPreferences } from './desktopPreferences';
import { Splash, type Surface, surfaceFromUrl } from './Splash';
import { readSurface } from './surfacePreference';
import './index.css';

initializeAppearance(window.electronAPI?.appearance);
initializeDesktopPreferences(window.electronAPI?.desktop);

// Keep one owner of the conversation store. An explicit recovery URL wins for
// this launch only. A startup error must leave a way back to the classic UI.
class DesktopBoundary extends React.Component<{ children: React.ReactNode }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return <main role="alert" className="grid h-screen place-content-center gap-4 bg-surface p-8 text-ink">
      <h1 className="text-xl font-semibold">The desktop could not open.</h1>
      <button className="rounded border border-line px-4 py-2" onClick={() => {
        const url = new URL(location.href);
        url.searchParams.set('surface', 'legacy');
        location.replace(url);
      }}>Open the classic interface</button>
    </main>;
  }
}

const root = ReactDOM.createRoot(document.getElementById('root')!);
function mount(surface: Surface) {
  const app = <App surface={surface} />;
  root.render(<React.StrictMode>
    <DesktopBoundary>{app}</DesktopBoundary>
  </React.StrictMode>);
}
async function start() {
  const surface = surfaceFromUrl() ?? await readSurface();
  if (surface === 'lambda') {
    try {
      await restoreLayout();
    } catch (error) {
      console.warn('[lambda] Could not open the saved desktop', error);
      mount('legacy');
      return;
    }
  }
  mount(surface);
}
root.render(<Splash />);
void start();
