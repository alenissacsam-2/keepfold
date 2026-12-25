import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { Bars, Btn, Tile } from '../../kit';
import { fmt, lang, t, tn } from '../../i18n';
import { copyText } from '../copy';
import { readerBus } from '../reader/bus';
import type { Home } from '../store';
import { explainItems, honestyOf, openMistakes, weekBars } from './model';
import { hasMinutes } from './paths';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The tiles about the learner, not one path: what to explain back, the mistakes to retry, answers this week. The overview shows
// all three; a path's detail shows the week of its own concepts. Their actions copy a prompt for Claude, as the whole page does.

export const Label = ({ children, right }: { children: ReactNode; right?: ReactNode }) => (
  <div className="st4-lab"><h2 className="t-label">{children}</h2>{right && <span className="t-data t-soft st4-right">{right}</span>}</div>
);

/** The days of a week as bars, today lit; a week with no answer says what to do instead of drawing empty axes. A path's week
 *  (it carries active minutes) draws the minutes; the overview's week draws answers. */
export function WeekTile({ days, today, title }: { days: { day: string; answers: number; minutes?: number }[] | undefined; today: string; title: string }) {
  const timed = hasMinutes(days), bars = weekBars(days, today, timed ? 'minutes' : 'answers');
  if (!bars) return null;
  if (!bars.total) return <Tile as="section" className="st4-tile st4-week" data-k="week"><Label>{title}</Label><p className="t-soft st4-none">{t('No answers yet this week. Start a review to put the first bar up.')}</p></Tile>;
  const dayAt = (d: { day: string }, weekday: 'short' | 'narrow') => fmt.date(d.day.slice(0, 10) + 'T12:00', { weekday });
  const labels = days!.map((d) => dayAt(d, 'short')), under = lang() === 'ml' ? days!.map((d) => dayAt(d, 'narrow')) : labels; // Malayalam's short names are whole words: wider than a bar, so its columns read the narrow forms
  const unit = (d: { answers: number; minutes?: number }) => (timed ? tn(d.minutes ?? 0, '{n} min', '{n} min') : tn(d.answers, '{n} answer', '{n} answers'));
  return (
    <Tile as="section" className="st4-tile st4-week" data-k="week">
      <Label right={timed ? t('{n} min this week', { n: bars.total }) : tn(bars.total, '{n} answer', '{n} answers')}>{title}</Label>
      <Bars
        values={bars.values} lit={bars.lit} labels={under}
        tips={days!.map((d, i) => `${labels[i]}: ${unit(d)}`)} counts={days!.map((d) => (timed ? d.minutes ?? 0 : d.answers))}
        label={timed
          ? t('Active minutes each day this week: {list}', { list: labels.map((l, i) => `${l} ${days![i].minutes ?? 0}`).join(', ') })
          : t('Graded answers each day this week: {list}', { list: labels.map((l, i) => `${l} ${days![i].answers}`).join(', ') })}
      />
    </Tile>
  );
}

/** The prerequisite to go back to, by the server's reason (`planner.remedial`): one string a reason, so each translates whole. */
const BACK: Record<string, (title: string) => string> = {
  'was never passed': (title) => t('Go back to {title} first: never passed', { title }),
  'is not solid yet': (title) => t('Go back to {title} first: not solid yet', { title }),
  'needs a refresh': (title) => t('Go back to {title} first: needs a refresh', { title }),
  'is likely forgotten': (title) => t('Go back to {title} first: likely forgotten', { title }),
};
const missed = (n: number) => (n === 1 ? t('missed once') : n === 2 ? t('missed twice') : t('missed {n} times', { n }));
export function MistakesTile({ h }: { h: Home }) {
  const rows = openMistakes(h), known = new Set(h.pages.map((p) => p.id));
  return (
    <Tile as="section" className="st4-tile st4-miss" data-k="mistakes">
      <Label>{t('Mistakes to retry')}</Label>
      {!rows.length && <p className="t-soft st4-none">{t('No open mistakes right now.')}</p>}
      <ul className="st4-mlist">
        {rows.map((m) => (
          <li key={m.id}>
            <span className="st4-mname">
              {known.has(m.id)
                ? <button type="button" className="st4-link" data-user-content onClick={(e) => readerBus.open(m.id, e.currentTarget)}>{m.title}</button>
                : <span data-user-content>{m.title}</span>}
              <em>{missed(m.count)}</em>
              {(m.back ?? []).map((b: any) => BACK[b.why] && <em key={b.id} className="st4-back" data-user-content>{BACK[b.why](b.title)}</em>)}
            </span>
            <Btn variant="secondary" sm onClick={() => void copyText(`/keepfold learn ${m.id}`)} aria-label={t('Retry: {title}', { title: m.title })}>{t('Retry')}<ChevronRight size={16} aria-hidden="true" /></Btn>
          </li>
        ))}
      </ul>
    </Tile>
  );
}

/** The learner model against reality: what the test forecasts said and how the tests went, and how much help was given against how
 *  right the learner is alone. Nothing here changes a level; it only shows. Null when there is nothing to compare yet. */
export function HonestyTile({ h }: { h: Home }) {
  const { forecast: f, offload: o } = honestyOf(h);
  if (!f && !o) return null;
  return (
    <Tile as="section" className="st4-tile st4-honest" data-k="honesty">
      <Label>{t('Reality check')}</Label>
      <ul className="st4-mlist">
        {f && <li><span className="st4-mname">{t('Test forecasts said {pct}% on average; you passed {passed} of {n}.', f)}</span></li>}
        {o && <li><span className="st4-mname">{t('Solution given in {given} of {total}; {pct} percent right on your own', o)}</span></li>}
      </ul>
    </Tile>
  );
}

const KIND: Record<string, () => string> = { unchecked: () => t('Taught, not yet checked'), asked: () => t('Asked, not graded') };
export function ExplainTile({ h }: { h: Home }) {
  const rows = explainItems(h).slice(0, 6);
  return (
    <Tile as="section" className="st4-tile st4-explain" data-k="explain">
      <Label>{t('To explain back')}</Label>
      <ul className="st4-mlist">
        {rows.map((i: any) => (
          <li key={i.id}>
            <span className="st4-mname"><span data-user-content>{i.title}</span><em>{(KIND[i.kind] ?? (() => ''))()}</em></span>
            <Btn variant="secondary" sm onClick={() => void copyText(`/keepfold learn ${i.id}`)} aria-label={t('Explain back: {title}', { title: i.title })}>{t('Explain')}</Btn>
          </li>
        ))}
      </ul>
      <Btn variant="secondary" className="st4-go" onClick={() => void copyText('/keepfold learn')} data-sound="keep">{t('Start explaining')}</Btn>
    </Tile>
  );
}
