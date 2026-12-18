import { BRAIN_KEYS, FULL_KEY } from './brain/keys';
import { t } from '../i18n';
import { bs, cycleView, toggleFull } from './brain/host';
import { escapeLayer, openPalette, palette } from './layers';
import { route, show } from './route';
import type { Section } from './sections';

const typing = (t: EventTarget | null) => {
  const e = t as HTMLElement | null;
  return !!e && (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT' || e.isContentEditable);
};

/** The dashboard's global keys (INVENTORY 5.1). Capture phase on the document, so Esc is seen
 *  before a Base UI dialog's own listener could change what is open. `sections` is read when a key is
 *  pressed, because Study comes and goes with the edition. */
export function installKeys(sections: () => Section[]): () => void {
  const on = (e: KeyboardEvent) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault(); // the one chord that works everywhere, also inside a field
      openPalette();
      return;
    }
    if (e.key === 'Escape') {
      if (palette.get().open) return; // the dialog closes itself
      if (escapeLayer()) e.preventDefault(); // a later listener (the Focus Lens) sees `defaultPrevented`
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || palette.get().open) return;
    if ((e.key === 'v' || e.key === 'V') && route.get().current === 'brain') { // V cycles the Brain tab's views, from any of them
      e.preventDefault();
      cycleView();
      return;
    }
    if (route.get().current === 'brain' && bs.get().view === '3d') { // E opens and leaves the full view; / is its search
      if (e.key.toUpperCase() === FULL_KEY) { e.preventDefault(); toggleFull(); return; }
      if (e.key === '/' && bs.get().full) { e.preventDefault(); document.getElementById('bq-full')?.focus(); return; }
    }
    // the brain and the 2D map use + - 0, arrows and A M G S; the outline uses arrows (the selector is split so Tailwind does not make a utility of the word)
    if ((e.target as Element | null)?.closest?.('.brain-host, .brain-map, .out' + 'line')) return;
    const list = sections(), n = +e.key;
    if (n >= 1 && n <= list.length) {
      e.preventDefault();
      show(list[n - 1]);
    }
  };
  document.addEventListener('keydown', on, true);
  return () => document.removeEventListener('keydown', on, true);
}

/** Every key the dashboard answers to, as Help lists them: this is the one list, kept beside the
 *  handler above so the two change together. `n` is how many section tabs there are (Study comes and
 *  goes). The Brain section is brain/keys.ts (D2), which keeps it true. */
export const keymap = (n: number): { k: string; t: string }[] => [
  { k: 'Ctrl+K', t: t('search pages, sections and commands') },
  { k: t('1 to {n}', { n: String(n) }), t: t('switch sections') },
  { k: t('Arrow keys'), t: t('in the section tabs: move between sections') },
  { k: 'Esc', t: t('close the reader or the search') },
  ...BRAIN_KEYS,
];
