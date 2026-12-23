import { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';
import { captionTiming, swapView, type Origin } from './motion';
import { applyPrefs } from './prefs';
import { captionFade } from './solar';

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
  applyPrefs(); // the other look choices (Appearance) ride along: one call, before the first paint, in the app and in the dashboard
}
const isDay = () => (html.dataset.theme ? html.dataset.theme === 'light' : html.dataset.sky ? html.dataset.sky !== 'night' : day.matches);
const modeNow = (): ThemeMode => { const t = chosen(); return t === 'day' ? 'light' : t === 'night' ? 'dark' : 'system'; };

// The theme change washes over the whole window from the control that asked (a root view transition, the motion module: a soft radial gradient
// spreading over 650 ms; a plain 300 ms fade when a key did it, 120 ms under reduced motion). While it runs the
// element transitions are off (class theme-flip, base.css), or every colour would transition inside the new picture and smear; the forced
// style read makes the flip render under that class.
// The change itself runs a frame later (the old picture is taken first), so flip returns a promise that settles once it has run.
function flip(mode: ThemeMode, from: Origin, commit: () => void): Promise<void> {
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
    flushSync(commit); // the hooks' state now, so the new picture already has the control's new look
    void getComputedStyle(html).color;
    applied();
  };
  // the native title bar fades as the wash crosses it (solar.ts tells the app); a hidden page skips the view transition, so the bar changes at once
  if (!document.hidden) captionFade(captionTiming(from));
  void swapView(apply, 'theme', from).then(() => {
    html.classList.remove('theme-flip');
    captionFade(null);
  });
  return ran;
}

// Where the wash starts: the click on the control, else the centre of the control in use (a key press, a tap the page has no point for), else the top right.
let last: { at: number; x: number; y: number } | null = null; // the last pointer press: a control that passes no origin (a segmented picker) still washes from its click
addEventListener('pointerdown', (e) => { last = { at: e.timeStamp, x: e.clientX, y: e.clientY }; }, true);
/** The origin of a click event: its point, or the centre of the element it came from when it has none (a key made the click). */
export function originOf(e: { clientX: number; clientY: number; currentTarget: EventTarget | null }): Origin {
  if (e.clientX || e.clientY) return { x: e.clientX, y: e.clientY };
  return centre(e.currentTarget as Element | null);
}
function centre(el: Element | null): Origin {
  const b = el?.getBoundingClientRect();
  return b && b.width ? { x: b.left + b.width / 2, y: b.top + b.height / 2 } : { x: innerWidth, y: 0 };
}
const fallback = (): Origin => (last && performance.now() - last.at < 1500 ? last : centre(document.activeElement && document.activeElement !== document.body ? document.activeElement : null));

export function useTheme(): { day: boolean; mode: ThemeMode; set: (m: ThemeMode, from?: Origin) => void; toggle: () => void } {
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
  const set = (m: ThemeMode, from?: Origin) => {
    void flip(m, from ?? fallback(), () => {
      setMode(m);
      setD(isDay());
    });
  };
  return { day: d, mode, set, toggle: () => set(isDay() ? 'dark' : 'light') };
}
