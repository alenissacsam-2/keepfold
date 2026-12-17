import { useMemo, type ReactNode } from 'react';
import { useStore } from '../../store';
import { langOf, t, tn } from '../../i18n';
import { dash, type Page } from '../store';
import { focusLobe, frameTopics, showInBrain } from './host';
import { railsOf } from './rails';

// What needs you: four short lists beside the brain, each button taking you to what it names. A list with nothing
// in it is not drawn. The picks are pure (rails.ts); the clicks reuse the Outline's and the List's own routes.
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <>
      <h3 className="rail-h">{title}</h3>
      <ul className="rail-list">{children}</ul>
    </>
  );
}
const pageRows = (pages: Page[]) => pages.map((p) => (
  <li key={p.id}><button type="button" className="linkbtn" lang={langOf(String(p.title))} onClick={() => void showInBrain(p.id)}>{p.title}</button></li>
));
const more = (n: number) => n > 0 && <li className="rail-note">{t('and {n} more', { n })}</li>;

export default function Rails() {
  const { home } = useStore(dash);
  const r = useMemo(() => (home ? railsOf(home) : null), [home]);
  if (!r) return null;
  const none = !r.week.length && !r.lonely.pages.length && !r.apart.length && !r.due.pages.length;
  return (
    <div className="rails" id="rails">
      <h2 className="rail-h">{t('Needs you')}</h2>
      {none && <p className="rail-note">{t('Nothing needs you right now.')}</p>}
      {r.week.length > 0 && (
        <Group title={t('This week')}>
          {r.week.map((x) => (
            <li key={x.id}><button type="button" className="linkbtn" lang={langOf(x.title)} onClick={() => focusLobe(x.id)}>{x.title}, {tn(x.n, '{n} page this week', '{n} pages this week')}</button></li>
          ))}
        </Group>
      )}
      {r.lonely.pages.length > 0 && <Group title={t('Pages with no links')}>{pageRows(r.lonely.pages)}{more(r.lonely.more)}</Group>}
      {r.apart.length > 0 && (
        <Group title={t('Topics not linked')}>
          {r.apart.map(({ a, b }) => (
            <li key={a.id + b.id}><button type="button" className="linkbtn" onClick={() => void frameTopics([a.id, b.id])}>{t('{a} and {b} have no links between them', { a: a.title, b: b.title })}</button></li>
          ))}
        </Group>
      )}
      {r.due.pages.length > 0 && <Group title={t('Due for review')}>{pageRows(r.due.pages)}{more(r.due.more)}</Group>}
    </div>
  );
}
