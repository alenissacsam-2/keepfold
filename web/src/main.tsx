import '../../src/keepfold/assets/brain3d.js'; // the 3D engine: it sets window.KeepfoldBrain (read by dash/brain/host.ts)
import { initGlass } from './glass';
import { startReactions } from './reactions';
import { startSky } from './solar'; // first: it reads ?sky= before the app cleans the address bar
import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, MotionConfig, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import App from './App';
import ErrorBoundary from './ErrorBoundary';
import MascotStory from './MascotStory';
import MdStory from './dash/MdStory';
import { loadFirst } from './dash/store';
import './input';
import { api, embedded } from './api';
import { setEdition } from './actions';
import { drawWhenReady } from './firstpaint';
import { preloadSection } from './lifecycle';
import { parseHash } from './sections';
import { setSpaces } from './state';
import { paintStaticShell } from './shell/fold';
import { groupOf } from './shell/nav';
import { applyTheme } from './theme';
import './base.css';
import './print.css';
import './dash/dash.css';
import './dash/brain.css';
import './dash/reader.css';
import './parts.css';
import './setup.css';
import './kit/kit.css';
import './dash/home/home.css';
import './shell/shell.css';
import './launch.css';
import './shell/tokens.css'; // last: it lays the glass material over the sheets, the dialog, the toast and the chrome above

applyTheme(); // before the first paint, so a chosen theme never flashes the other one
document.documentElement.toggleAttribute('data-page-night', location.hash.startsWith('#brain')); // the Brain is a night stage: its first picture is already in the night set, not a light page that turns dark (Shell.tsx keeps it from here)
paintStaticShell(); // the shell in the page's HTML takes the rail's chosen width
startSky(); // the sky layers and html[data-sky]; after applyTheme, which a chosen theme overrides the sun with
initGlass(); // Tier 2 glass in Chromium
startReactions(); // sounds and mascot moods, from data-sound and data-dock

// #mascot and #md are story pages (no key, no fetch); every other address is the one document, Home, Brain and Study or the app's pages. The
// app CSP has no unsafe-inline: Base UI renders no style element (disableStyleElements) and motion is
// used only through `m` and `animate`, which write through CSSOM.
// The page the address names is drawn with its first data in hand (firstpaint.ts): the edition (the rail's places) and that page's own answer (the first home, or the app section).
const story = location.hash.startsWith('#mascot') || location.hash === '#md';
const section = parseHash(location.hash.slice(1));
const first = story || embedded() ? [] : [
  api<{ edition?: string; spaces?: unknown }>('/api/business').then((b) => { setEdition(b.edition); setSpaces(b.spaces); }),
  ...(groupOf(location.hash) === 'dash' ? [loadFirst()] : section && section !== 'settings' ? [preloadSection(section)] : []),
];
await drawWhenReady(
  createRoot(document.getElementById('root')!),
  <CSPProvider disableStyleElements>
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domMax} strict>
        <ErrorBoundary report={embedded() ? undefined : (p, b) => api(p, b, false, true)}>
          {location.hash.startsWith('#mascot') ? <MascotStory /> : location.hash === '#md' ? <MdStory /> : <App />}
        </ErrorBoundary>
      </LazyMotion>
    </MotionConfig>
  </CSPProvider>,
  first,
);
