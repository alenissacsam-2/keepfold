import { Monitor, Moon, Sun } from 'lucide-react';
import { useEffect, useState } from 'react';
import Tip from '../Tip';
import { t } from '../i18n';

// The dashboard's theme control: System, Light or Dark. Same storage key as the app ('keepfold-theme': 'day' | 'night'); System
// removes the key, so the page follows the device again. The flip turns transitions off for one frame (tokens.css `.theme-flip`).
type Choice = 'system' | 'light' | 'dark';
const KEY = 'keepfold-theme';
const html = document.documentElement;

function read(): Choice {
  try {
    const t = localStorage.getItem(KEY) || localStorage.getItem('keepfold-app-theme');
    return t === 'day' ? 'light' : t === 'night' ? 'dark' : 'system';
  } catch {
    return 'system'; /* storage off */
  }
}

function apply(c: Choice) {
  html.classList.add('theme-flip');
  if (c === 'system') delete html.dataset.theme;
  else html.dataset.theme = c;
  try {
    if (c === 'system') {
      localStorage.removeItem(KEY);
      localStorage.removeItem('keepfold-app-theme');
    } else localStorage.setItem(KEY, c === 'light' ? 'day' : 'night');
  } catch {
    /* storage off */
  }
  requestAnimationFrame(() => requestAnimationFrame(() => html.classList.remove('theme-flip')));
}

const OPTS: [Choice, string, typeof Sun][] = [['system', t('System'), Monitor], ['light', t('Light'), Sun], ['dark', t('Dark'), Moon]];

export default function ThemeSwitch() {
  const [c, setC] = useState(read);
  useEffect(() => {
    const f = (e: StorageEvent) => { if (e.key === KEY || e.key === null) setC(read()); };
    addEventListener('storage', f);
    return () => removeEventListener('storage', f);
  }, []);
  return (
    <div className="dtheme" role="radiogroup" aria-label={t('Theme')}>
      {OPTS.map(([k, label, Icon]) => (
        <Tip key={k} label={label} side="bottom">
          <button
            type="button"
            role="radio"
            className="dbtn dtheme-b"
            aria-checked={c === k}
            aria-label={label}
            tabIndex={c === k ? 0 : -1}
            onClick={() => { setC(k); apply(k); }}
            onKeyDown={(e) => {
              const i = OPTS.findIndex((o) => o[0] === c), d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
              if (!d) return;
              e.preventDefault();
              const n = OPTS[(i + d + OPTS.length) % OPTS.length][0];
              setC(n);
              apply(n);
              requestAnimationFrame(() => e.currentTarget.parentElement?.parentElement?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus());
            }}
          >
            <Icon size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </Tip>
      ))}
    </div>
  );
}
