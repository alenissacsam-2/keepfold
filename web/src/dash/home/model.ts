import { t } from '../../i18n';
import type { Home, Page } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What the dashboard shares about the home data: days, states, the edition, the feed (glance.ts has what the Home tiles say).

export const MON = [t('Jan'), t('Feb'), t('Mar'), t('Apr'), t('May'), t('Jun'), t('Jul'), t('Aug'), t('Sep'), t('Oct'), t('Nov'), t('Dec')];
export const isDay = (s: unknown): s is string => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}/.test(s);
export const fmtDay = (s: string | null | undefined) => (isDay(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s || '');
export const fmtMonth = (s: string) => `${MON[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}`;
// copied text becomes the user's own message, so it carries ids only, never note titles
export const loopPrompt = (id: string) => `Let's work on the open loop [[${id}]] from Keepfold.`;

// the kit's State shape for each study state (ink only): filled, half, empty
export const STATE_SHAPE: Record<string, 'ok' | 'warn' | 'off'> = { solid: 'ok', practiced: 'ok', learning: 'warn', needs_refresh: 'warn', unverified: 'off', not_started: 'off' };
export const STATE_WORD: Record<string, string> = {
  solid: t('Solid'), practiced: t('Practiced'), learning: t('Learning'), needs_refresh: t('Needs refresh'), unverified: t('Unverified'), not_started: t('Not started'),
};
/** A concept's state in words: Solid means checked (an answer key, your own click or a kept spot-check); Solid on an AI app's word alone reads Practiced. The gates still read both as solid. */
export const stateWord = (c: { state?: string | null; ai_only?: boolean }): string =>
  c.state === 'solid' && c.ai_only ? t('Practiced') : STATE_WORD[c.state ?? ''] ?? '';
/** The tooltip that says what Solid rests on, for a checked Solid concept only. */
export const stateHint = (c: { state?: string | null; ai_only?: boolean }): string | undefined =>
  c.state === 'solid' && !c.ai_only ? t('Checked by you or an answer key') : undefined;
export const GROUPS: Record<string, string> = {
  unchecked: t('Taught, not yet checked'), asked: t('Asked, not graded'), confident_miss: t('Confident miss'), track: t('Plan steps'),
  warmup: t('Warm-up'), refresh: t('Refresh'), new: t('Ready to learn'),
};

// The planner's reason lines (planner.py), English with numbers in them: worded here; any other line shows as the server sent it.
const WHY: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^Ready to learn$/, () => t('Ready to learn')], [/^Warm-up after a break$/, () => t('Warm-up after a break')],
  [/^One more check after a break$/, () => t('One more check after a break')], [/^Needs one checked answer$/, () => t('Needs one checked answer')], [/^Taught, not yet checked$/, () => t('Taught, not yet checked')],
  [/^Taught today, not yet checked$/, () => t('Taught today, not yet checked')], [/^Taught yesterday, not yet checked$/, () => t('Taught yesterday, not yet checked')],
  [/^Taught (\d+) days ago, not yet checked$/, (m) => t('Taught {n} days ago, not yet checked', { n: m[1] })],
  [/^(\d+) asked, not graded$/, (m) => t('{n} asked, not graded', { n: m[1] })], [/^confident miss on (\d+)$/, (m) => t('confident miss on {n}', { n: m[1] })],
];
export const whyText = (why: string): string => { for (const [re, f] of WHY) { const m = re.exec(why); if (m) return f(m); } return why; };

export type Ed = { personal: boolean; studies: boolean };
export function edition(h: Home): Ed {
  const personal = ['personal', 'business'].includes(String(h.edition));
  return { personal, studies: h.studies !== false && !personal };
}
export const todayOf = (h: Home) => h.day || String(h.as_of ?? '').slice(0, 10);

// the feed's items for one range; Personal and Business show no study rows (an old quiz, say)
const STUDY_KINDS = ['ask', 'taught', 'quiz', 'result', 'problem'];
export const feedItems = (h: Home, range: 'today' | 'week', personal: boolean) =>
  ((h.feed?.[range] || []) as any[]).filter((i) => !personal || !STUDY_KINDS.includes(i.kind));
export const feedKey = (i: any) => [i.ts, i.kind, i.id, i.title].join('\n');
export const hhmm = (ts: string) => {
  const t = new Date(ts);
  return isNaN(+t) ? '' : `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`;
};

/** A lobe's data colour: the slot the brain map stores for it (`brain.lobes[].slot`, 1 to 8, 0 or none: no colour), as
 *  the same token the Brain tab paints it with, so a topic is one colour on both and a reorder of the clusters moves nothing. */
export function regionColor(h: Home, lobeId: string | null | undefined): string | null {
  const l = ((h.brain?.lobes ?? []) as { id: string; slot?: number }[]).find((x) => x.id === lobeId);
  const slot = l?.slot;
  return typeof slot === 'number' && Number.isInteger(slot) && slot >= 1 && slot <= 8 ? `var(--color-data-${slot})` : null;
}
