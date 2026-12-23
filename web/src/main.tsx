import { initGlass } from './glass';
import { startReactions } from './reactions';
import { startSky } from './solar'; // first: it reads ?sky= before the app cleans the address bar
import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, MotionConfig, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import App from './App';
import MascotStory from './MascotStory';
import MdStory from './dash/MdStory';
import './input';
import { api, embedded } from './api';
import { setEdition } from './actions';
import { drawWhenReady } from './firstpaint';
import { preloadSection } from './lifecycle';
import { parseHash } from './sections';
import { setSpaces } from './state';
import { paintStaticShell } from './shell/fold';
import { applyTheme } from './theme';
import './base.css';
import './parts.css';
import './setup.css';
import './kit/kit.css';
import './shell/shell.css';
import './shell/tokens.css'; // last: it lays the glass material over the sheets, the dialog, the toast and the chrome above

applyTheme(); // before the first paint, so a chosen theme never flashes the other one
paintStaticShell(); // the shell in the page's HTML takes the rail's chosen width
startSky(); // the sky layers and html[data-sky]; after applyTheme, which a chosen theme overrides the sun with
initGlass(); // Tier 2 glass in Chromium
startReactions(); // sounds and mascot moods, from data-sound and data-dock

// #mascot and #md are story pages (no key, no fetch); every other address is the app. The
// app CSP has no unsafe-inline: Base UI renders no style element (disableStyleElements) and motion is
// used only through `m` and `animate`, which write through CSSOM.
// The page the address names is drawn with its first data in hand (firstpaint.ts): the edition (the rail's places) and that page's own answer.
const story = location.hash.startsWith('#mascot') || location.hash === '#md';
const section = parseHash(location.hash.slice(1));
const first = story || embedded() ? [] : [
  api<{ edition?: string; spaces?: unknown }>('/api/business').then((b) => { setEdition(b.edition); setSpaces(b.spaces); }),
  ...(section && section !== 'settings' ? [preloadSection(section)] : []),
];
await drawWhenReady(
  createRoot(document.getElementById('root')!),
  <CSPProvider disableStyleElements>
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domMax} strict>
        {location.hash.startsWith('#mascot') ? <MascotStory /> : location.hash === '#md' ? <MdStory /> : <App />}
      </LazyMotion>
    </MotionConfig>
  </CSPProvider>,
  first,
);
