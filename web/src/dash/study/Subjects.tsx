import { Ring, Tile } from '../../kit';
import { fmt, t, tn } from '../../i18n';
import { closeBrackets } from '../home/words';
import { firstClause, type Subject } from './model';

// "Your subjects": the study plans going at once, one card each. Shared by the Study page (a row of cards) and Home (a short list).

const day = (iso: string) => fmt.date(iso.slice(0, 10) + 'T12:00', { day: 'numeric', month: 'short' });

/** "Module 2 of 5"; a plan with no modules (a real-world track) says the first clause of its summary instead, or nothing. */
export const stepLine = (s: Subject) => (s.step ? t('Module {n} of {of}', { n: s.step.n, of: s.step.of }) : closeBrackets(firstClause(s.summary)));

/** When the plan was last studied, or when it was started. */
export function whenLine(s: Subject, today: string): string {
  if (s.last) return s.last === today ? t('Studied today') : t('Last studied {day}', { day: day(s.last) });
  return s.started === today ? t('Started today') : t('Started {day}', { day: day(s.started) });
}

const dueLine = (n: number) => (n > 0 ? tn(n, '{n} due', '{n} due') : '');

function Card({ s, today }: { s: Subject; today: string }) {
  const step = stepLine(s), due = dueLine(s.due);
  return (
    <Tile as="li" className="st4-subj">
      <div className="st4-subj-top">
        {s.pct != null && <Ring value={s.pct} hot size={40} label={t('{pct}% of the modules done', { pct: s.pct })} />}
        <h3 className="t-title st4-subj-t" data-user-content>{s.title}</h3>
      </div>
      {step && <p className="st4-subj-step" data-user-content>{step}</p>}
      <p className="st4-subj-meta t-soft">{whenLine(s, today)}{due && <> · <b className="st4-subj-due">{due}</b></>}</p>
    </Tile>
  );
}

/** The row of cards above the scenario content. One plan is one card; two or more are the parallel case. */
export default function Subjects({ rows, today }: { rows: Subject[]; today: string }) {
  if (!rows.length) return null;
  return (
    <section className="st4-subjects" aria-labelledby="st4-subj-h" data-count={rows.length}>
      <h2 id="st4-subj-h" className="t-label">{rows.length > 1 ? t('Your subjects, studied side by side') : t('Your subject')}</h2>
      <ul className="st4-subj-row">{rows.map((s) => <Card key={s.id} s={s} today={today} />)}</ul>
    </section>
  );
}
