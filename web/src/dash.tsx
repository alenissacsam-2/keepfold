import '../../src/keepfold/assets/brain3d.js'; // the 3D engine: it sets window.KeepfoldBrain (read by dash/brain/host.ts)
import { initGlass } from './glass';
import { startReactions } from './reactions';
import { startSky } from './solar'; // first: it reads ?sky= before the app cleans the address bar
import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, MotionConfig, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import DashApp from './dash/App';
import ErrorBoundary from './ErrorBoundary';
import { dapi } from './dash/api';
import { LIVE } from './dash/mode';
import { loadFirst } from './dash/store';
import { drawWhenReady } from './firstpaint';
import './input'; // html[data-input]: a key or a pointer (the input module, base.css)
import { paintStaticShell } from './shell/fold';
import { applyTheme } from './theme';
import './base.css';
import './print.css';
import './dash/dash.css';
import './dash/brain.css';
import './dash/reader.css';
import './kit/kit.css';
import './dash/home/home.css';
import './shell/shell.css';
import './launch.css';
import './shell/tokens.css'; // last: it lays the glass material over the reader, the palette, the dialog, the toast and the chrome above

applyTheme(); // before the first paint, so a chosen theme never flashes the other one
paintStaticShell(); // the shell in the page's HTML takes the rail's chosen width
document.documentElement.toggleAttribute('data-page-night', location.hash.startsWith('#brain')); // the Brain is a night stage: its first picture is already in the night set, not a light page that turns dark (Shell.tsx keeps it from here)
startSky(); // the sky layers and html[data-sky]; after applyTheme, which a chosen theme overrides the sun with
initGlass(); // Tier 2 glass in Chromium
startReactions(); // sounds and mascot moods, from data-sound and data-dock

// The dashboard document (/, and the snapshot): the same CSP rules as the app. Base UI
// renders no style element (disableStyleElements) and motion is used only through `m` and `animate`.
await drawWhenReady(
  createRoot(document.getElementById('root')!),
  <CSPProvider disableStyleElements>
    <MotionConfig reducedMotion="user">
      <LazyMotion features={domMax} strict>
        <ErrorBoundary report={LIVE ? dapi : undefined}>
          <DashApp />
        </ErrorBoundary>
      </LazyMotion>
    </MotionConfig>
  </CSPProvider>,
  [loadFirst()], // the first home before the first paint (firstpaint.ts)
);
