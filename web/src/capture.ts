import './theme.css';
import './mascot.css';
import './capture.css';

// Quick capture's box (the desktop app's hotkey): one line, Enter saves it through POST /api/capture,
// Esc or the box losing focus hides it (the text stays for the next open). Text goes in with
// textContent only; the key arrives once in the URL, as on the app page. Behaviour is the old
// capture.js, word for word; the page's markup is static so it paints before this script runs.
const T = new URLSearchParams(location.search).get('t') || '';
history.replaceState(null, '', location.pathname);
const input = document.getElementById('cap') as HTMLInputElement;
const hint = document.getElementById('cap-hint') as HTMLElement;
const msg = document.getElementById('cap-msg') as HTMLElement;
const mascot = document.querySelector('.cap-mascot') as SVGElement;
const SHOW_MS = 1200; // a saved line's result, then the box hides and clears
const TAG = /(?<![\w:/])\/\/(pref|fact|forget):/i; // tags.TAG's start
const WHAT = {
  pref: 'Enter saves it as your preference (//pref)',
  fact: 'Enter saves it about you (//fact)',
  forget: 'Enter forgets it about you (//forget)',
};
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
  else delete html.dataset.theme;
}
// what Enter will do with the line as typed now (the server's own three kinds)
function what(text: string) {
  const m = TAG.exec(text);
  if (m) return WHAT[m[1].toLowerCase() as keyof typeof WHAT];
  if (/^https?:\/\/\S+$/i.test(text.trim())) return 'Enter saves this link';
  return 'Enter adds it to today’s journal';
}
function say(text: string, kind?: 'ok' | 'bad') {
  if (msg.textContent !== text) msg.textContent = text; // a live region: only a real change is read out
  hint.className = 'cap-hint' + (kind ? ' ' + kind : '');
}
const update = () => {
  if (shown === null) say(`${what(input.value)}. Esc closes.`);
};
async function send(path: string, body: object) {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let data: { error?: string; said?: string } = {};
  try {
    data = await r.json();
  } catch {
    /* no body */
  }
  if (r.status === 401) throw new Error('This box lost its key. Quit Keepfold and start it again.');
  if (!r.ok) throw new Error(data.error || `The app answered ${r.status}.`);
  return data;
}
const hide = () => {
  send('/api/capture/hide', {}).catch(() => {
    /* the app is gone */
  });
};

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
  if (!busy) {
    shown = null;
    update();
  }
});
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.isComposing) {
    e.preventDefault();
    save();
  }
  if (e.key === 'Escape') {
    e.preventDefault();
    hide();
  }
});
window.addEventListener('blur', hide);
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
theme();
update();
input.focus();
