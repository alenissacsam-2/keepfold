// Words of a page as the UI shows them: its day titles, its chat header lines and the line a search hit shows.
// Plain functions (no words, no DOM), so node --test runs them as is; titleText.ts gives them their words.

export type DayTitle = { kind: 'journal' | 'browsing' | 'calendar'; day: string; priv: boolean };
const DAY_TITLE = /^(Journal|Browsing|Calendar) (\d{4}-\d{2}(?:-\d{2})?)( \(private\))?$/;

/** The day behind a title an importer or the day pages write ("Journal 2026-12-22", "Calendar 2026-11"); null for any other title. */
export function splitDayTitle(title: string): DayTitle | null {
  const m = DAY_TITLE.exec(title.trim());
  if (!m) return null;
  const kind = m[1].toLowerCase() as DayTitle['kind'], month = m[2].length === 7;
  return month === (kind === 'calendar') ? { kind, day: m[2], priv: !!m[3] } : null; // a calendar names a month, the others a day
}

export type ChatHead = { mine: boolean };
const TIMELINE = /^Timeline:[^\n]*\bSource: [^\xB7\n]+/;
const HEAD_LINE = /^(?:When|Who): .*$/;

/** A chat page's body without the header lines the importer writes (Timeline, When, Who): what they say is in the page's
 *  meta row. `head` is null when the body has none (a note of your own). */
export function splitChatHead(body: string): { head: ChatHead | null; body: string } {
  const lines = body.split('\n');
  const at = lines.slice(0, 12).findIndex((l) => TIMELINE.test(l));
  if (at < 0) return { head: null, body };
  const mine = /\bMy turns only\b/.test(lines[at]);
  const kept = lines.filter((l, i) => i !== at && !(i < 12 && HEAD_LINE.test(l)));
  return { head: { mine }, body: kept.join('\n').replace(/\n{3,}/g, '\n\n') };
}

// the text a search hit reads: no headings, turn marks, [[ ]] or Markdown punctuation
const turnless = (s: string) => s.replace(/^#{1,6}\s.*$/gm, ' ').replace(/^\s*[-+]\s+(?:\d{4}-\d{2}-\d{2}\s+)?/gm, '').replace(/\*\*(?:Me|AI):\*\*/g, ' ');
const flat = (s: string) => s.replace(/\[\[(?:[^\]|]*\|)?([^\]]*)\]\]/g, '$1').replace(/\bchat-\d{4}-\d{2}-\d{2}-[\w-]+/g, '').replace(/[#*_`>|]/g, '').replace(/\s+/g, ' ').trim();

/** The text of a page a search reads: its body without the header lines, headings and turn marks. */
export const searchText = (body: string): string => flat(turnless(splitChatHead(body).body));

const END = /[.!?]\s|\n/g;
/** The sentence of `text` around its first match of `words` (all lower case), at most `max` characters, cut at a word. */
export function sentenceAround(text: string, words: string[], max = 110): string {
  const low = text.toLowerCase();
  const at = Math.min(...words.map((w) => low.indexOf(w)).filter((j) => j >= 0));
  if (!isFinite(at)) return '';
  let from = 0, to = text.length;
  for (const m of text.matchAll(END)) { if (m.index < at) from = m.index + m[0].length; else { to = m.index + 1; break; } }
  const s = text.slice(from, to).trim();
  if (s.length <= max) return s;
  const start = Math.max(0, at - from - 30); // keep a little before the match
  let w = s.slice(start, start + max);
  if (start > 0) w = w.replace(/^\S*\s/, ''); // a part word at the front
  if (start + max < s.length) w = w.replace(/\s\S*$/, ''); // and at the back
  return (start > 0 ? '…' : '') + w + (start + max < s.length ? '…' : '');
}

const esc = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
/** `text` split into runs, each marked when it is one of `words` (case blind). */
export function marked(text: string, words: string[]): { s: string; hit: boolean }[] {
  const ws = words.filter(Boolean);
  if (!ws.length) return [{ s: text, hit: false }];
  const out: { s: string; hit: boolean }[] = [];
  let last = 0;
  for (const m of text.matchAll(new RegExp(ws.map(esc).join('|'), 'gi'))) {
    if (m.index > last) out.push({ s: text.slice(last, m.index), hit: false });
    out.push({ s: m[0], hit: true });
    last = m.index + m[0].length;
  }
  return last < text.length ? [...out, { s: text.slice(last), hit: false }] : out;
}
