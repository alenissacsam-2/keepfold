import { t, tn } from '../../i18n';
import type { Home, Page } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What Home draws, as plain functions over the home data (the old dashboard script's lines 100-125, 1796-1848, 2462-2478).

export const MON = [t('Jan'), t('Feb'), t('Mar'), t('Apr'), t('May'), t('Jun'), t('Jul'), t('Aug'), t('Sep'), t('Oct'), t('Nov'), t('Dec')];
export const isDay = (s: unknown): s is string => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}/.test(s);
export const fmtDay = (s: string | null | undefined) => (isDay(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s || '');
export const fmtMonth = (s: string) => `${MON[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}`;
export const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;
// copied text becomes the user's own message, so it carries ids only, never note titles
export const loopPrompt = (id: string) => `Let's work on the open loop [[${id}]] from Keepfold.`;

// the kit's State shape for each study state (ink only): filled, half, empty
export const STATE_SHAPE: Record<string, 'ok' | 'warn' | 'off'> = { solid: 'ok', learning: 'warn', needs_refresh: 'warn', unverified: 'off', not_started: 'off' };
export const STATE_WORD: Record<string, string> = {
  solid: t('Solid'), learning: t('Learning'), needs_refresh: t('Needs refresh'), unverified: t('Unverified'), not_started: t('Not started'),
};
export const GROUPS: Record<string, string> = {
  unchecked: t('Taught, not yet checked'), asked: t('Asked, not graded'), confident_miss: t('Confident miss'), track: t('Plan steps'),
  warmup: t('Warm-up'), refresh: t('Refresh'), new: t('Ready to learn'),
};

// The planner's reason lines (planner.py), English with numbers in them: worded here; any other line shows as the server sent it.
const WHY: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^Ready to learn$/, () => t('Ready to learn')], [/^Warm-up after a break$/, () => t('Warm-up after a break')],
  [/^One more check after a break$/, () => t('One more check after a break')], [/^Taught, not yet checked$/, () => t('Taught, not yet checked')],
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

export type Item = { time: string; id: string; title: string; why: string; lobe?: string | null; subject?: any; state?: string; word?: string; prompt: string };

/** Next up: tests and deadlines in the next 2 days, then each subject's next steps (the most recently
 *  studied first), then due loops and decisions. */
export function nextUpItems(h: Home, byId: Map<string, Page>): Item[] {
  const today = todayOf(h), items: Item[] = [], lobeOf = (id: string) => byId.get(id)?.cluster ?? null;
  for (const a of h.exams || h.assessments || []) {
    if (a.days_left == null || a.days_left < 0 || a.days_left > 2) continue;
    items.push({ time: a.days_left === 0 ? t('Today') : tn(a.days_left, 'In {n} day', 'In {n} days'), id: a.id,
      title: [a.company || a.id, a.kind].filter(Boolean).join(', '), why: a.kind === 'deadline' ? t('Deadline') : t('Assessment'),
      lobe: lobeOf(a.id), word: t('Due'), prompt: `/keepfold mock ${a.id}` });
  }
  let first = true;
  for (const g of h.next_up || [{ subject: null, items: h.today || [] }]) {
    for (const i of g.items) {
      const now = h.next_up ? first : i.kind === 'unchecked' || i.kind === 'asked';
      first = false;
      items.push({ time: now ? t('Now') : t('Next'), id: i.id, title: i.title, why: i.why_code === 'due_review' ? t('Due for review') : whyText(i.why || '') || GROUPS[i.kind] || '',
        lobe: g.subject ? g.subject.id : lobeOf(i.id), subject: g.subject, state: i.state,
        prompt: i.kind === 'refresh' || i.kind === 'review' ? '/keepfold review' : i.id ? `/keepfold learn ${i.id}` : '/keepfold learn' });
    }
  }
  const dated = (d: string) => (d === today ? t('Today') : fmtDay(d));
  for (const l of h.loops || []) {
    if (!isDay(l.due) || l.due > today) continue;
    items.push({ time: dated(l.due), id: l.id, title: l.title, why: t('Open loop'), lobe: lobeOf(l.id), word: t('Open'), prompt: loopPrompt(l.id) });
  }
  for (const f of h.follow_ups || []) {
    if (!isDay(f.review_on) || f.review_on > today) continue;
    items.push({ time: dated(f.review_on), id: f.id, title: f.title, why: t('Decision to revisit'), lobe: lobeOf(f.id), word: t('Due'), prompt: loopPrompt(f.id) });
  }
  return items;
}

/* Home's group boards: in the order of how much of the vault serves each (dashboard.signals, a stable
   sort, so ties keep this order), or as pinned (app.home_layout). A group at 0 hides, study exactly as
   the Study tab does; all at 0 is Home as it always was. */
export type Group = 'study' | 'build' | 'research';
export const HOME_GROUPS: Group[] = ['study', 'build', 'research'];
export function homeOrder(h: Home, pin: Group[] | null): Group[] {
  const s = h.signals || {}, r = h.recent_signals || {};
  if (pin) return [...pin, ...HOME_GROUPS.filter((k) => !pin.includes(k))];
  const by = HOME_GROUPS.slice().sort((a, b) => (s[b] || 0) - (s[a] || 0));
  const picked = ((h.pick_order || []) as Group[]).filter((k) => HOME_GROUPS.includes(k));
  if (!picked.length) return by;
  // the picks: groups with activity in the last 30 days by that activity, then the rest in pick order
  const lit = by.filter((k) => r[k] > 0).sort((a, b) => r[b] - r[a]);
  return [...lit, ...picked.filter((k) => !lit.includes(k)), ...by.filter((k) => !lit.includes(k) && !picked.includes(k))];
}
export function homeGroups(h: Home, pin: Group[] | null, studies: boolean): Group[] {
  const s = h.signals || {}, none = HOME_GROUPS.every((k) => !s[k]);
  return homeOrder(h, pin).filter((k) => (k === 'study' ? studies : none || s[k] > 0));
}
export const pinFrom = (v: unknown): Group[] | null => (Array.isArray(v) ? v.filter((k): k is Group => HOME_GROUPS.includes(k)) : null);

// the feed's items for one range; Personal and Business show no study rows (an old quiz, say)
const STUDY_KINDS = ['ask', 'taught', 'quiz', 'result', 'problem'];
export const feedItems = (h: Home, range: 'today' | 'week', personal: boolean) =>
  ((h.feed?.[range] || []) as any[]).filter((i) => !personal || !STUDY_KINDS.includes(i.kind));
export const feedKey = (i: any) => [i.ts, i.kind, i.id, i.title].join('\n');
export const hhmm = (ts: string) => {
  const t = new Date(ts);
  return isNaN(+t) ? '' : `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`;
};

// the Get started steps, ticked from the vault (`connected` comes from the app)
export const GS_STEPS = [t('Tell Keepfold one thing about you'), t('Connect an AI app'), t('Bring in what you already have')];
export function ticksOf(h: Home): boolean[] | null {
  const st = h.get_started;
  return st ? [!!st.fact, !!h.connected, !!st.imported] : null;
}

/** A lobe's data colour: the slot the brain map stores for it (`brain.lobes[].slot`, 1 to 8, 0 or none: no colour), as
 *  the same token the Brain tab paints it with, so a topic is one colour on both and a reorder of the clusters moves nothing. */
export function regionColor(h: Home, lobeId: string | null | undefined): string | null {
  const l = ((h.brain?.lobes ?? []) as { id: string; slot?: number }[]).find((x) => x.id === lobeId);
  const slot = l?.slot;
  return typeof slot === 'number' && Number.isInteger(slot) && slot >= 1 && slot <= 8 ? `var(--color-data-${slot})` : null;
}
