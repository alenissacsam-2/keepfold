import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import '../../src/keepfold/assets/brain3d.js'; // the engine: it sets window.KeepfoldBrain (read by dash/brain/host.ts)
import DashApp from './dash/App';
import { applyTheme } from './theme';
import './theme.css';
import './dash/tokens.css';
import './shell.css';
import './dash/dash.css';
import './dash/frame.css';
import './dash/paper.css';
import './dash/home.css';
import './dash/you.css';
import './dash/ideas.css';
import './dash/brain.css';
import './dash/library.css';
import './dash/glass.css';
import './dash/catalogue.css';
import './dash/scroll.css';

applyTheme(); // before the first paint, so a chosen theme never flashes the other one

// The dashboard document (/next-dash, and the snapshot): the same CSP rules as the app. Base UI
// renders no style element (disableStyleElements) and motion is used only through `m` and `animate`.
createRoot(document.getElementById('root')!).render(
  <CSPProvider disableStyleElements>
    <LazyMotion features={domMax} strict>
      <DashApp />
    </LazyMotion>
  </CSPProvider>,
);
