import { endMood, keep, noteTyping, setHungry, setMood } from './eyes';
import { armSound, getSoundMode, play, type SoundName } from './sound';

// How the page answers a touch, with no component importing this: screens only put attributes on their
// elements, and these document-level listeners do the rest.
//   data-sound="tap | keep | skip | voice"  a click on it plays that sound; a keep also folds the mascot
//   data-sound="error"                      the sound plays when such an element appears
//   data-dock                               on the Ask / keep bar's container: typing in it makes the mascot listen
//   a drag over the window carrying text, a link or files: every mascot gets hungry; a drop that a drop zone
//   really takes (a file on the chat sheet or the upload box) is a kept thing, so the mascot chomps
// Nothing happens for a disabled control, and a mascot mood is set only while a mascot is awake (eyes.ts).

const CLICKS = new Set<string>(['tap', 'keep', 'skip', 'voice']);
const SPOT = '[data-sound]';
const OFF = ':disabled, [aria-disabled="true"]';
const ANTICIPATE_MS = 900; // a press that never lands lets go by itself
const FOLD_MS = 300;
const LISTEN_MS = 1600; // typing stops, the mascot stops listening
const ERROR_GAP_MS = 600; // a burst of error surfaces is one sound
const PAUSE_MS = 700; // typing rests this long: the lid twitches once
const HUNGRY_MS = 800; // dragover repeats while a drag is over the page; silence this long means it left
const CARRIES = ['Files', 'text/plain', 'text/uri-list', 'text/html'];
// the drop zones that already take a dropped file (chat/state.tsx's sheet, setup/history.tsx's upload box)
const ZONES = '.chat-sheet, .drop';

const spot = (e: Event, name?: string) => {
  const el = (e.target instanceof Element ? e.target : null)?.closest<HTMLElement>(SPOT);
  return el && !el.matches(OFF) && (!name || el.dataset.sound === name) ? el : null;
};

const carries = (e: DragEvent) => !!e.dataTransfer && CARRIES.some((type) => e.dataTransfer!.types.includes(type));
/** A drop that an existing drop zone takes: a file, onto a zone that is not busy. */
function taken(e: DragEvent) {
  const zone = e.target instanceof Element ? e.target.closest(ZONES) : null;
  return !!zone && !!e.dataTransfer?.files.length && !zone.querySelector('[aria-disabled="true"]');
}
/** Where a drag has left the window: its last event has no element under it and sits on or past an edge. */
const leftWindow = (e: DragEvent) =>
  !e.relatedTarget && (e.clientX <= 0 || e.clientY <= 0 || e.clientX >= innerWidth || e.clientY >= innerHeight);

function startDrag() {
  let timer = 0;
  const hunger = (on: boolean) => {
    clearTimeout(timer);
    setHungry(on);
    if (on) timer = window.setTimeout(() => setHungry(false), HUNGRY_MS);
  };
  const opts = { capture: true, passive: true };
  for (const type of ['dragenter', 'dragover']) document.addEventListener(type, (e) => carries(e as DragEvent) && hunger(true), opts);
  document.addEventListener('dragleave', (e) => leftWindow(e as DragEvent) && hunger(false), opts);
  document.addEventListener('dragend', () => hunger(false), opts);
  document.addEventListener('drop', (e) => {
    hunger(false);
    if (taken(e as DragEvent)) keep();
  }, opts);
}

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
  let pause = 0;
  document.addEventListener('input', (e) => {
    if (!inDock(e)) return;
    setMood('listen', LISTEN_MS);
    const field = e.target as HTMLInputElement;
    const box = field.getBoundingClientRect();
    const at: [number, number] = [box.left + box.width / 2, box.top + box.height / 2];
    noteTyping((field.value ?? '').length, (e as InputEvent).data === ' ', at);
    clearTimeout(pause);
    pause = window.setTimeout(() => noteTyping((field.value ?? '').length, true, at), PAUSE_MS);
  }, { passive: true });
  document.addEventListener('focusout', (e) => {
    const dock = inDock(e);
    if (dock && !dock.contains((e as FocusEvent).relatedTarget as Node | null)) endMood('listen');
  }, { passive: true });

  startDrag();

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
