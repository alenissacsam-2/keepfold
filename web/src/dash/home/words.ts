import { BookOpen, FileText, Lightbulb, Link, MessageSquare, Mic, User, type LucideIcon } from 'lucide-react';
import { fmt, lang, meta, t } from '../../i18n';
import { fmtDay, isDay } from './model';

// The small words and shapes the tiles share.

/** The icon and the mineral hue (0 to 4, the --cat-N tokens) of a kind of page; a kind with no entry is a plain note. */
export const KIND: Record<string, { icon: LucideIcon; hue: number }> = {
  note: { icon: FileText, hue: 0 }, resource: { icon: Link, hue: 1 }, journal: { icon: BookOpen, hue: 3 }, person: { icon: User, hue: 2 },
  chat: { icon: MessageSquare, hue: 2 }, voice: { icon: Mic, hue: 4 }, loop: { icon: Lightbulb, hue: 3 }, decision: { icon: Lightbulb, hue: 1 },
};
export const kindOf = (kind: string) => KIND[kind] ?? KIND.note;

const rtf = (() => { try { return new Intl.RelativeTimeFormat(meta().locale, { numeric: 'auto' }); } catch { return new Intl.RelativeTimeFormat('en', { numeric: 'auto' }); } })();
/** "2 minutes ago", "3 hours ago", else the day: how long ago a page was kept (the stamp is the brain's, in UTC when it carries no zone). */
export function since(ts: string | null, now = Date.now()): string {
  if (!ts) return '';
  const at = Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(ts) ? ts : ts + 'Z');
  if (isNaN(at)) return '';
  const min = Math.max(0, Math.round((now - at) / 6e4));
  if (min < 60) return rtf.format(-min, 'minute');
  if (min < 24 * 60) return rtf.format(-Math.round(min / 60), 'hour');
  return isDay(ts) ? fmtDay(ts) : fmt.date(at, { day: 'numeric', month: 'short' });
}
/** True when the stamp is from the same calendar day as `now`. */
export const isToday = (ts: string | null, now = Date.now()) => !!ts && new Date(/Z$|[+-]\d\d:?\d\d$/.test(ts) ? ts : ts + 'Z').toDateString() === new Date(now).toDateString();

/** Two letters for a name: the first letters of its first two words ("Asha Devi" is AD), else its first two letters ("Gemini" is GE). */
export function initials(name: string): string {
  const w = name.split(/\s+/).filter(Boolean).map((x) => Array.from(x));
  return (w.length > 1 ? w[0][0] + w[1][0] : (w[0] ?? ['?']).slice(0, 2).join('')).toUpperCase();
}

/** "11:20": the clock of a stamp. */
export const clock = (ts: string) => { const d = new Date(ts); return isNaN(+d) ? '' : `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; };

/** The short weekday name of a day (a column's name: Mon, Tue; the full day is its accessible name). One letters repeat (T and T, S and S; Hindi's श for शनि and शुक्र), so those get the short names. Malayalam's short names are whole words that break inside a seven-bar column; its narrow ones (തി, ചൊ, ബു) are two letters and all different. */
export const dayLetter = (day: string) => new Intl.DateTimeFormat(meta().locale, { weekday: lang() === 'ml' ? 'narrow' : 'short', timeZone: 'UTC' }).format(new Date(day + 'T00:00:00Z'));
export const dayLong = (day: string) => new Intl.DateTimeFormat(meta().locale, { weekday: 'long', timeZone: 'UTC' }).format(new Date(day + 'T00:00:00Z'));

export const KIND_WORDS: Record<string, string> = {
  concept: t('Concept'), domain: t('Domain'), area: t('Area'), project: t('Project'), resource: t('Resource'), note: t('Note'), decision: t('Decision'),
  journal: t('Journal'), me: t('About me'), mistake: t('Mistake'), problem: t('Problem'), assessment: t('Assessment'), application: t('Application'),
  track: t('Track'), session: t('Session'), loop: t('Loop'), person: t('Person'), chat: t('Chat'), rollup: t('Digest'),
};
export const kindWord = (k: string) => KIND_WORDS[k] ?? t('Other');

/** A line cut short must not leave a "(" open: it ends before the bracket that was never closed ("Maths (Unit 1…" is "Maths…"). */
export function closeBrackets(line: string | null): string | null {
  if (!line) return line;
  const open = line.lastIndexOf('(');
  if (open < 0 || line.indexOf(')', open) >= 0) return line;
  const kept = line.slice(0, open).trimEnd();
  return kept ? kept + '…' : null;
}
