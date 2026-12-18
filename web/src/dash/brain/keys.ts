import { t } from '../../i18n';

/** The Brain section of Help's keyboard list. `aria` names the keys the engine's box announces in
 *  `aria-keyshortcuts` (a test compares the two, so Help can never drift from the engine); L and the
 *  outline's keys are the page's own. */
export const ENGINE_ARIA = 'ArrowLeft ArrowRight ArrowUp ArrowDown + - 0 Escape Backspace [ ] F A M G R S';

export const BRAIN_KEYS: { k: string; t: string; aria?: string }[] = [
  { k: t('In the brain'), t: t('drag to turn, scroll to zoom, arrows turn (in Today, Left and Right step through today\'s pages), + and − zoom, 0 resets the view'), aria: 'ArrowLeft ArrowRight ArrowUp ArrowDown + - 0' },
  { k: t('In the brain'), t: t('Esc goes back one level (page, topic, overview); double-click empty space for the overview; double-click a page or topic name to peel its topic out (again, or Esc, puts it back)'), aria: 'Escape' },
  { k: t('With a page selected'), t: t('[ and ] step to the previous or next connection, Backspace returns to the previous page, F frames the selection'), aria: '[ ] Backspace F' },
  { k: t('With the brain focused'), t: t('A, M, G and R switch Activity, Mastery, Growth and Memory; S turns spin on or off; L opens Look'), aria: 'A M G R S' },
  { k: t('In the Brain tab'), t: t('V cycles the views: 3D brain, Galaxy, 2D map, List') },
  { k: t('In Look'), t: t('presets, then switches and sliders for each part of the brain; Esc closes it') },
  { k: t('In the brain outline'), t: t('arrows move and open, Enter selects') },
  { k: t('In the 2D map'), t: t('+ and − zoom, 0 resets the view, arrows pan, Esc unpicks; the outline and the list reach each page by keyboard') },
];
