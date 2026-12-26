import { t } from '../../i18n';
import { SHOWN, inOrder, type Need } from './needsQueue';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The yes or no questions of the review view (GET /api/review), each with the calls Needs you itself makes for it (makers.tsx).

// the shown text of a line, as plain words: a markdown link or image keeps its label only (never a link on Home)
const plainLine = (s: unknown) => String(s ?? '').replace(/!\[[^\]]*\]\([^)]*\)/g, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').trim();

/** The questions of "Today's 5" that a yes or no answers; any other kind of card (two lines that conflict, a line that steers an AI)
 *  is answered in Needs you. At most SHOWN, the ones in `later` last. `answered` ones are gone at once, before the list is asked again. */
export function needsQueue(view: any, later: string[] = [], answered: ReadonlySet<string> = new Set()): Need[] {
  const find = (rows: any[] | undefined, key: string) => (rows || []).find((r) => r.key === key);
  const make: Record<string, (x: any, id: string) => Need> = {
    pending: (x, id) => ({ id, kind: t('Waiting for your approval'), text: plainLine(x.text),
      yes: { path: '/api/review/approve', body: { key: x.key }, said: t('Approved.') },
      no: { path: '/api/review/dismiss', body: { key: x.key }, said: t('Dismissed. It will not be suggested again.') },
      change: t('Yes adds it to your page, and AI apps start getting it. Not right keeps it out for good.') }),
    rule: (x, id) => ({ id, kind: t('Corrections you repeat'), text: t('You told {count} chats: {text}', { count: String(x.chats), text: plainLine(x.text) }),
      yes: { path: '/api/review/rule/approve', body: { key: x.key }, said: x.page === 'core' ? t('Added to your core lines.') : t('Added to your preferences.') },
      no: { path: '/api/review/rule/dismiss', body: { key: x.key }, said: t('Dismissed. It will not be suggested again.') },
      change: t('Yes adds it to your lines, so AI apps follow it from now on.') }),
    goal: (x, id) => ({ id, kind: t('Still your goal?'), text: plainLine(x.text),
      yes: { path: '/api/review/still', body: { id: x.id }, said: t('Kept.') },
      no: { path: '/api/review/retire', body: { id: x.id }, said: t('Retired.') },
      // a goal is not a guess: "Not right" would read as "wrong" and quietly retire it
      yesText: t('Still true'), noText: t('Retire goal'), change: t('Still true confirms it again. Retire moves it to Past.') }),
    outside: (x, id) => ({ id, kind: t('Changed outside Keepfold: keep? me/{page}', { page: x.page }), text: plainLine(x.text),
      yes: { path: '/api/review/outside/keep', body: { key: x.key }, said: t('Kept. AI apps get the line from now on.') },
      no: { path: '/api/review/outside/remove', body: { key: x.key }, said: t('Removed. AI apps do not get it.') },
      yesText: t('Keep'), noText: t('Remove'), change: t('Keep lets AI apps have it. Remove takes it off the page.') }),
  };
  const rows: Record<string, any[] | undefined> = { pending: view?.pending, rule: view?.rules, goal: view?.stale, outside: view?.outside };
  const all = ((view?.today as any[]) || []).flatMap((c) => {
    const x = make[c.type] && !answered.has(`${c.type}:${c.key}`) && find(rows[c.type], c.key);
    return x ? [make[c.type](x, `${c.type}:${c.key}`)] : [];
  });
  return inOrder(all.slice(0, SHOWN), later);
}
