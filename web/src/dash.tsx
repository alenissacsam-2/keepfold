import { initGlass } from './glass';
import { startReactions } from './reactions';
import { startSky } from './solar'; // first: it reads ?sky= before the app cleans the address bar
import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import '../../src/keepfold/assets/brain3d.js'; // the engine: it sets window.KeepfoldBrain (read by dash/brain/host.ts)
import DashApp from './dash/App';
import { applyTheme } from './theme';
import './base.css';
import './dash/dash.css';
import './dash/paper.css';
import './dash/home.css';
import './dash/you.css';
import './dash/ideas.css';
import './dash/brain-slot.css';
import './dash/brain.css';
import './dash/reader.css';
import './dash/catalogue.css';
import './dash/scroll.css';
import './kit/kit.css';
import './dash/home/home.css';
import './shell/shell.css';
import './shell/tokens.css'; // last: it lays the glass material over the reader, the palette, the dialog, the toast and the chrome above

applyTheme(); // before the first paint, so a chosen theme never flashes the other one
startSky(); // the sky layers and html[data-sky]; after applyTheme, which a chosen theme overrides the sun with
initGlass(); // Tier 2 glass in Chromium
startReactions(); // sounds and mascot moods, from data-sound and data-dock

// The dashboard document (/, and the snapshot): the same CSP rules as the app. Base UI
// renders no style element (disableStyleElements) and motion is used only through `m` and `animate`.
createRoot(document.getElementById('root')!).render(
  <CSPProvider disableStyleElements>
    <LazyMotion features={domMax} strict>
      <DashApp />
    </LazyMotion>
  </CSPProvider>,
);
