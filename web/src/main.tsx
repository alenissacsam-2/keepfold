import { CSPProvider } from '@base-ui/react/csp-provider';
import { LazyMotion, domMax } from 'motion/react';
import { createRoot } from 'react-dom/client';
import App from './App';
import MascotStory from './MascotStory';
import { applyTheme } from './theme';
import './theme.css';
import './shell.css';

applyTheme(); // before the first paint, so a chosen theme never flashes the other one

// #mascot is the component's story page (no key, no fetch); every other address is the app. The
// app CSP has no unsafe-inline: Base UI renders no style element (disableStyleElements) and motion is
// used only through `m` and `animate`, which write through CSSOM.
createRoot(document.getElementById('root')!).render(
  <CSPProvider disableStyleElements>
    <LazyMotion features={domMax} strict>
      {location.hash.startsWith('#mascot') ? <MascotStory /> : <App />}
    </LazyMotion>
  </CSPProvider>,
);
