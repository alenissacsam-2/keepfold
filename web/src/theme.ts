import { useEffect, useState } from 'react';

// One key with Home (the dashboard): 'keepfold-theme' is 'day' or 'night'; 'keepfold-app-theme' was
// this page's own key before and is only read. data-theme on <html> is set only once the user chose
// (light or dark); until then prefers-color-scheme decides, live (theme.css).
const KEY = 'keepfold-theme';
const html = document.documentElement;
const day = matchMedia('(prefers-color-scheme: light)');

function chosen(): 'day' | 'night' | null {
  try {
    const t = localStorage.getItem(KEY) || localStorage.getItem('keepfold-app-theme');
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
const isDay = () => (html.dataset.theme ? html.dataset.theme === 'light' : day.matches);

export function useTheme(): { day: boolean; toggle: () => void } {
  const [d, setD] = useState(isDay);
  useEffect(() => {
    const f = () => setD(isDay());
    day.addEventListener('change', f);
    return () => day.removeEventListener('change', f);
  }, []);
  return {
    day: d,
    toggle() {
      const next = isDay() ? 'night' : 'day';
      html.dataset.theme = next === 'day' ? 'light' : 'dark';
      try {
        localStorage.setItem(KEY, next);
      } catch {
        /* storage off */
      }
      setD(next === 'day');
    },
  };
}
