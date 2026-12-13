import { escapeLayer, openPalette, palette } from './layers';
import { show } from './route';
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
    // the brain uses + - 0, arrows and A M G S; the outline uses arrows (the selector is split so Tailwind does not make a utility of the word)
    if ((e.target as Element | null)?.closest?.('.brain-host, .out' + 'line')) return;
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
 *  goes). The brain, Look and outline lines belong to the Brain tab (D2), which keeps them true. */
export const keymap = (n: number): { k: string; t: string }[] => [
  { k: 'Ctrl+K', t: 'search pages, sections and commands' },
  { k: `1 to ${n}`, t: 'switch sections' },
  { k: 'Arrow keys', t: 'in the section tabs: move between sections' },
  { k: 'Esc', t: 'close the reader or the search' },
  { k: 'In the brain', t: 'drag to turn, scroll to zoom, arrows turn (in Today, Left and Right step through today\'s pages), + and − zoom, 0 resets the view' },
  { k: 'In the brain', t: 'Esc goes back one level (page, region, overview); double-click empty space for the overview; double-click a page or region name to peel its region out (again, or Esc, puts it back)' },
  { k: 'With a page selected', t: '[ and ] step to the previous or next connection, Backspace returns to the previous page, F frames the selection' },
  { k: 'With the brain focused', t: 'A, M and G switch Activity, Mastery and Growth; S turns spin on or off; L opens Look' },
  { k: 'In Look', t: 'presets, then switches and sliders for each part of the brain; Esc closes it' },
  { k: 'In the brain outline', t: 'arrows move and open, Enter selects' },
];
