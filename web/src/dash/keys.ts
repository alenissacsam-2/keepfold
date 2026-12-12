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
