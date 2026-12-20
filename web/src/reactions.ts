import { endMood, setMood } from './eyes';
import { armSound, getSoundMode, play, type SoundName } from './sound';

// How the page answers a touch, with no component importing this: screens only put attributes on their
// elements, and these document-level listeners do the rest.
//   data-sound="tap | keep | skip | voice"  a click on it plays that sound; a keep also folds the mascot
//   data-sound="error"                      the sound plays when such an element appears
//   data-dock                               on the Ask / keep bar's container: typing in it makes the mascot listen
// Nothing happens for a disabled control, and a mascot mood is set only while a mascot is awake (eyes.ts).

const CLICKS = new Set<string>(['tap', 'keep', 'skip', 'voice']);
const SPOT = '[data-sound]';
const OFF = ':disabled, [aria-disabled="true"]';
const ANTICIPATE_MS = 900; // a press that never lands lets go by itself
const FOLD_MS = 300;
const LISTEN_MS = 1600; // typing stops, the mascot stops listening
const ERROR_GAP_MS = 600; // a burst of error surfaces is one sound

const spot = (e: Event, name?: string) => {
  const el = (e.target instanceof Element ? e.target : null)?.closest<HTMLElement>(SPOT);
  return el && !el.matches(OFF) && (!name || el.dataset.sound === name) ? el : null;
};

let started = false;

/** Listen for data-sound clicks, [data-dock] typing and error surfaces. Call once per page. */
export function startReactions() {
  if (started) return;
  started = true;
  armSound();

  let last = -Infinity; // one touch, one sound: a switch's click can reach the document twice
  document.addEventListener('pointerdown', (e) => {
    if (spot(e, 'keep')) setMood('anticipate', ANTICIPATE_MS);
  }, { passive: true });
  document.addEventListener('click', (e) => {
    const el = spot(e);
    const name = el?.dataset.sound;
    if (!name || !CLICKS.has(name)) return;
    if (name === 'keep') setMood('fold', FOLD_MS);
    else endMood('anticipate');
    if (e.timeStamp - last < 40) return;
    if (play(name as SoundName)) last = e.timeStamp;
  }, { passive: true });

  const inDock = (e: Event) => (e.target instanceof Element ? e.target.closest('[data-dock]') : null);
  document.addEventListener('input', (e) => {
    if (inDock(e)) setMood('listen', LISTEN_MS);
  }, { passive: true });
  document.addEventListener('focusout', (e) => {
    const dock = inDock(e);
    if (dock && !dock.contains((e as FocusEvent).relatedTarget as Node | null)) endMood('listen');
  }, { passive: true });

  // an error surface that appears: one soft sound
  let heard = -Infinity;
  new MutationObserver((records) => {
    if (getSoundMode() === 'off' || document.hidden) return;
    for (const r of records) {
      for (const n of r.addedNodes) {
        if (!(n instanceof Element) || !(n.matches('[data-sound="error"]') || n.querySelector('[data-sound="error"]'))) continue;
        const now = performance.now();
        if (now - heard < ERROR_GAP_MS) return;
        heard = now;
        play('error');
        return;
      }
    }
  }).observe(document.body, { childList: true, subtree: true });
}
