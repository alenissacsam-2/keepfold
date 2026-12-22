import { useEffect, useState } from 'react';
import { swapView } from './motion';

// One key with Home (the dashboard): 'keepfold-theme' is 'day' or 'night'; 'keepfold-app-theme' was
// this page's own key before and is only read. data-theme on <html> is set only once the user chose
// (light or dark); until then the sky decides (html[data-sky], solar.ts: night is dark), live. Three modes: System (no key),
// Light (day) and Dark (night).
const KEY = 'keepfold-theme';
const OLD = 'keepfold-app-theme';
const html = document.documentElement;
const day = matchMedia('(prefers-color-scheme: light)');
export type ThemeMode = 'system' | 'light' | 'dark';

function chosen(): 'day' | 'night' | null {
  try {
    const t = localStorage.getItem(KEY) || localStorage.getItem(OLD);
    return t === 'day' || t === 'night' ? t : null;
  } catch {
    return null; /* storage off */
  }
}
export function applyTheme() {
  const t = chosen();
  if (t) html.dataset.theme = t === 'day' ? 'light' : 'dark';
  else delete html.dataset.theme;
}
const isDay = () => (html.dataset.theme ? html.dataset.theme === 'light' : html.dataset.sky ? html.dataset.sky !== 'night' : day.matches);
const modeNow = (): ThemeMode => { const t = chosen(); return t === 'day' ? 'light' : t === 'night' ? 'dark' : 'system'; };

// The theme change cross-fades the whole window (a root view transition, the motion module: 300 ms, 120 ms under reduced motion). While it runs the
// element transitions are off (class theme-flip, base.css), or every colour would transition inside the new picture and smear; the forced
// style read makes the flip render under that class.
// The change itself runs a frame later (the old picture is taken first), so flip returns a promise that settles once it has run.
function flip(mode: ThemeMode): Promise<void> {
  html.classList.add('theme-flip');
  let applied: () => void = () => {};
  const ran = new Promise<void>((done) => { applied = done; });
  const apply = () => {
    try {
      if (mode === 'system') {
        localStorage.removeItem(KEY);
        localStorage.removeItem(OLD);
      } else localStorage.setItem(KEY, mode === 'light' ? 'day' : 'night');
    } catch {
      /* storage off */
    }
    if (mode === 'system') delete html.dataset.theme;
    else html.dataset.theme = mode;
    void getComputedStyle(html).color;
    applied();
  };
  void swapView(apply, 'theme').then(() => html.classList.remove('theme-flip'));
  return ran;
}

export function useTheme(): { day: boolean; mode: ThemeMode; set: (m: ThemeMode) => void; toggle: () => void } {
  const [d, setD] = useState(isDay);
  const [mode, setMode] = useState(modeNow);
  useEffect(() => {
    const f = () => setD(isDay());
    day.addEventListener('change', f); // before the sky script runs, the device decides
    const sky = new MutationObserver(f); // the sky changes phase (solar.ts)
    sky.observe(html, { attributes: true, attributeFilter: ['data-sky'] });
    return () => {
      day.removeEventListener('change', f);
      sky.disconnect();
    };
  }, []);
  const set = (m: ThemeMode) => {
    void flip(m).then(() => {
      setMode(m);
      setD(isDay());
    });
  };
  return { day: d, mode, set, toggle: () => set(isDay() ? 'dark' : 'light') };
}
