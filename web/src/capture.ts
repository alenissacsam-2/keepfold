import './shell/tokens.css';
import './mascot.css';
import './capture.css';
import { t, tn } from './i18n';

// Quick capture's box (the desktop app's hotkey): one line, Enter saves it through POST /api/capture,
// Esc or the box losing focus hides it (the text stays for the next open). Text goes in with
// textContent only; the key arrives once in the URL, as on the app page. Behaviour is the old
// capture.js, word for word; the page's markup is static so it paints before this script runs.
// A line that starts with ? is a search instead (G31): Enter lists up to five saved pages under the
// input (POST /api/capture/recall), Up and Down choose, Enter opens one in the app's window.
const T = new URLSearchParams(location.search).get('t') || '';
history.replaceState(null, '', location.pathname);
const input = document.getElementById('cap') as HTMLInputElement;
const hint = document.getElementById('cap-hint') as HTMLElement;
const msg = document.getElementById('cap-msg') as HTMLElement;
const mascot = document.querySelector('.cap-mascot') as SVGElement;
const list = document.getElementById('cap-list') as HTMLElement;
const sheet = document.querySelector('.cap-sheet') as HTMLElement;
const pin = document.getElementById('cap-pin') as HTMLButtonElement;
const keep = document.getElementById('cap-keep') as HTMLButtonElement;
const close = document.getElementById('cap-close') as HTMLButtonElement;
const count = document.getElementById('cap-count') as HTMLElement;
const chips = document.getElementById('cap-chips') as HTMLElement;
let pinned = false; // a pinned box stays open when the window loses focus (Esc and Close still hide it)
const SHOW_MS = 1200; // a saved line's result, then the box hides and clears
const TAG = /(?<![\w:/])\/\/(pref|fact|forget):/i; // tags.TAG's start
type Hit = { id: string; title: string; excerpt: string; day: string; origin: string };
let hits: Hit[] = []; // the listed pages of a ? line; [] while no list shows
let active = 0;
let busy = false;
let shown: string | null = null; // a result on the hint line until the box hides

// one key with the app page and Home; data-theme is light or dark only once chosen (theme.css)
function theme() {
  let t: string | null = null;
  try {
    t = localStorage.getItem('keepfold-theme') || localStorage.getItem('keepfold-app-theme');
  } catch {
    /* storage off */
  }
  const html = document.documentElement;
  if (t === 'day' || t === 'night') html.dataset.theme = t === 'day' ? 'light' : 'dark';
  else html.dataset.theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'; // System: the page's own script runs, so the media block that styles a script-less page is off (tokens.css)
}
// what Enter will do with the line as typed now (the server's own three kinds)
// whole sentences per kind, so a translation can order the words; the hint always ends "Esc closes."
function what(text: string) {
  if (text.startsWith('?')) return t('Enter shows what you saved about it. Esc closes.');
  const m = TAG.exec(text);
  if (m) {
    const kind = m[1].toLowerCase();
    if (kind === 'pref') return t('Enter saves it as your preference (//pref). Esc closes.');
    if (kind === 'fact') return t('Enter saves it about you (//fact). Esc closes.');
    return t('Enter forgets it about you (//forget). Esc closes.');
  }
  if (/^https?:\/\/\S+$/i.test(text.trim())) return t('Enter saves this link. Esc closes.');
  return text.trim() ? t('Enter adds it to today’s journal. //fact: saves it about you. Esc closes.') : t('Enter adds it to today’s journal. Esc closes.');
}
function say(text: string, kind?: 'ok' | 'bad') {
  if (msg.textContent !== text) msg.textContent = text; // a live region: only a real change is read out
  hint.className = 'cap-hint' + (kind ? ' ' + kind : '');
}
const update = () => {
  controls();
  if (shown === null) say(what(input.value));
};
// Keep is off while the line is empty; the counter shows from 800 characters of the 1000 the server takes
function controls() {
  const n = input.value.length;
  keep.disabled = !input.value.trim();
  count.hidden = n < 800;
  count.textContent = `${n}/${input.maxLength}`;
}
type Reply = { error?: string; said?: string; hits?: Hit[] };
async function send(path: string, body: object): Promise<Reply> {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let data: Reply = {};
  try {
    data = await r.json();
  } catch {
    /* no body */
  }
  if (r.status === 401) throw new Error(t('This box lost its key. Quit Keepfold and start it again.'));
  if (!r.ok) throw new Error(data.error || t('The app answered {status}.', { status: r.status }));
  return data;
}
// the box is as tall as its content (the app resizes the window, its top edge fixed); a window that cannot
// resize keeps its size and the sheet scrolls
const fit = () =>
  send('/api/capture/size', { h: hits.length ? sheet.scrollHeight + 2 : 0 }).catch(() => {
    /* the app is gone */
  });
function clearList() {
  if (!hits.length && list.hidden) return;
  hits = [];
  list.replaceChildren();
  list.hidden = true;
  for (const a of ['role', 'aria-expanded', 'aria-controls', 'aria-activedescendant']) input.removeAttribute(a);
}
const hide = () => {
  clearList(); // the app shrinks a grown box as it hides it
  send('/api/capture/hide', {}).catch(() => {
    /* the app is gone */
  });
};

// The day as ago.ts's daysAgo says it ("today", "yesterday", "N days ago" under a week), then the date ("12 Dec"), then where the
// page came from. Not imported: a module shared with the app's script would be a second built file the server has no route for.
function meta(h: Hit) {
  const d = new Date(h.day + 'T12:00');
  const n = Math.round((new Date().setHours(12, 0, 0, 0) - d.getTime()) / 864e5);
  const when = isNaN(d.getTime()) ? '' : n < 7 ? ago(n)
    : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric' });
  return [when, h.origin].filter(Boolean).join(', ');
}
// "today", "yesterday" or "N days ago" (under a week): the words, not the number, are the translation's
function ago(n: number) {
  // n < 7 here (meta's branch); a day of 0 or less is today
  return n <= 0 ? t('today') : n === 1 ? t('yesterday') : tn(n, '{n} day ago', '{n} days ago');
}
function mark(i: number) {
  active = i;
  list.querySelectorAll('[role=option]').forEach((o, j) => o.setAttribute('aria-selected', String(j === i)));
  input.setAttribute('aria-activedescendant', 'cap-o' + i);
  document.getElementById('cap-o' + i)?.scrollIntoView({ block: 'nearest' });
}
function show(found: Hit[]) {
  hits = found;
  list.replaceChildren(
    ...found.map((h, i) => {
      const row = document.createElement('li');
      row.id = 'cap-o' + i;
      row.className = 'cap-opt';
      row.setAttribute('role', 'option');
      for (const [cls, text] of [['cap-t', h.title], ['cap-m', meta(h)], ['cap-x', h.excerpt]]) {
        const span = document.createElement('span');
        span.className = cls;
        span.textContent = text;
        row.append(span);
      }
      row.addEventListener('mousedown', (e) => e.preventDefault()); // focus stays in the input
      row.addEventListener('click', () => open(i));
      return row;
    }),
  );
  list.hidden = false;
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-expanded', 'true');
  input.setAttribute('aria-controls', 'cap-list');
  mark(0);
}
async function recall() {
  const q = input.value.slice(1).trim();
  if (busy || !q) return;
  busy = true;
  const asked = input.value;
  try {
    const r = await send('/api/capture/recall', { q });
    if (input.value !== asked) return; // edited meanwhile: that answer is stale
    if (!r.hits?.length) {
      shown = t('Nothing saved matches that yet.');
      say(shown);
    } else {
      show(r.hits);
      const n = r.hits.length;
      shown = tn(
        n,
        '{n} saved page matches. Up and Down choose, Enter opens, Esc closes.',
        '{n} saved pages match. Up and Down choose, Enter opens, Esc closes.',
      );
      say(shown);
      fit();
    }
  } catch (e) {
    shown = (e as Error).message;
    say(shown, 'bad');
  } finally {
    busy = false;
  }
}
async function open(i: number) {
  const h = hits[i];
  if (!h || busy) return;
  busy = true;
  try {
    await send('/api/capture/open', { id: h.id }); // the app hides the box and shows the page
    clearList();
    shown = null;
    update();
  } catch (e) {
    shown = (e as Error).message;
    say(shown, 'bad');
  } finally {
    busy = false;
  }
}

async function save() {
  if (busy || !input.value.trim()) return;
  busy = true;
  try {
    const r = await send('/api/capture', { text: input.value });
    shown = r.said ?? '';
    say(shown, 'ok');
    mascot.dataset.state = 'saving'; // happy eyes; the slip drops unless motion is reduced
    setTimeout(() => {
      input.value = '';
      shown = null;
      mascot.dataset.state = 'idle';
      update();
      hide();
    }, SHOW_MS);
  } catch (e) {
    // a refusal stays, with the torn-edge glyph; the text stays in the input
    shown = (e as Error).message;
    say(shown, 'bad');
  } finally {
    busy = false;
  }
}

input.addEventListener('input', () => {
  if (hits.length) {
    clearList();
    fit();
  }
  controls();
  if (!busy) {
    shown = null;
    update();
  }
});
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.isComposing) {
    e.preventDefault();
    if (hits.length) open(active);
    else if (input.value.startsWith('?')) recall();
    else save();
  }
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && hits.length && !e.isComposing) {
    e.preventDefault();
    mark(Math.min(hits.length - 1, Math.max(0, active + (e.key === 'ArrowDown' ? 1 : -1))));
  }
});
// Esc closes from any focused control (the chips, Pin, Keep), not only the line
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    e.preventDefault();
    hide();
  }
});
window.addEventListener('blur', () => {
  if (!pinned) hide();
});
pin.addEventListener('click', () => {
  pinned = !pinned;
  pin.setAttribute('aria-pressed', String(pinned));
});
keep.addEventListener('click', () => void save());
close.addEventListener('click', hide);
// a chip starts the line with its prefix (a line that already has one: the chip replaces it)
for (const c of chips.querySelectorAll<HTMLButtonElement>('.cap-chip')) {
  c.addEventListener('click', () => {
    const p = c.dataset.prefix ?? '';
    if (!input.value.startsWith(p)) input.value = (p + input.value.replace(/^(\?|\/\/\w+:)/, '')).slice(0, input.maxLength);
    input.focus();
    input.dispatchEvent(new Event('input'));
  });
}
const opened = () => {
  if (document.hidden) return;
  theme();
  if (!busy && hint.className.includes('bad')) shown = null; // a new open starts fresh
  update();
  input.focus();
};
window.addEventListener('focus', opened);
document.addEventListener('visibilitychange', opened);
window.addEventListener('storage', theme);
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', theme);
// the English in capture.html paints first; these swap in the language table's text
document.title = t('Quick capture');
input.placeholder = t('Write a thought or paste a link');
input.setAttribute('aria-label', t('Quick capture'));
list.setAttribute('aria-label', t('Pages you saved'));
chips.setAttribute('aria-label', t('Start a line'));
chips.querySelector('[data-prefix="?"]')?.setAttribute('aria-label', t('Search saved pages'));
pin.textContent = t('Pin');
keep.textContent = t('Keep');
close.textContent = t('Close');
theme();
update();
input.focus();
