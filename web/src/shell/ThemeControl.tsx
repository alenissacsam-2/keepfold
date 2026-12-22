import { Monitor } from 'lucide-react';
import { useRef, type KeyboardEvent } from 'react';
import { Icon, MoonGlyph, SunGlyph } from '../kit';
import Tip from '../Tip';
import { t } from '../i18n';
import { originOf, useTheme, type ThemeMode } from '../theme';

const MODES: { id: ThemeMode; icon: typeof Monitor; label: () => string }[] = [
  { id: 'system', icon: Monitor, label: () => t('System') },
  { id: 'light', icon: SunGlyph, label: () => t('Light') },
  { id: 'dark', icon: MoonGlyph, label: () => t('Dark') },
];

/** The one theme control: System, Light, Dark as three icon segments, the chosen one lit by a pill that glides (the sidebar and the phone's
 *  More sheet carry it; Appearance has the labelled twin). A radio group: arrows choose, Home and End jump, only the chosen one is a tab stop. */
export default function ThemeControl() {
  const { mode, set } = useTheme();
  const box = useRef<HTMLDivElement>(null);
  const at = MODES.findIndex((m) => m.id === mode);
  const go = (i: number) => {
    set(MODES[i].id);
    box.current?.querySelectorAll<HTMLElement>('[role="radio"]')[i]?.focus();
  };
  const key = (e: KeyboardEvent, i: number) => {
    const to = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: MODES.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    go((to + MODES.length) % MODES.length);
  };
  return (
    <div ref={box} className="ks-theme" role="radiogroup" aria-label={t('Theme')} style={{ ['--i' as string]: at }}>
      <span className="ks-theme-pill" aria-hidden="true" />
      {MODES.map((m, i) => (
        <Tip key={m.id} label={m.label()} side="right">
          <button type="button" role="radio" aria-checked={m.id === mode} aria-label={m.label()} tabIndex={m.id === mode ? 0 : -1} onClick={(e) => set(m.id, originOf(e))} onKeyDown={(e) => key(e, i)}>
            <Icon icon={m.icon} size={16} />
          </button>
        </Tip>
      ))}
    </div>
  );
}
