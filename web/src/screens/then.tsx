import { useEffect, useState, type ReactNode } from 'react';
import { Panel, Empty, Choices } from '../settings/ui';
import { Input } from '../kit';
import { api } from '../api';
import { fmt, t } from '../i18n';
import { STATE_WORD } from '../dash/home/model';

/* About you > Then and now: the you of a past day against the you of today (GET /api/then?day=, a read-only fold of the pages and the log in keepfold.then).
   A month chip is that month's last day. Every text from a page (a line, a concept, a project, a journal line) is untrusted and drawn as text, never as markup. */
type Line = { page: string; id: string; text: string; until?: string; since?: string; now?: string };
type Moved = { id: string; title: string; then: string; now: string };
type Started = { kind: string; id: string; title: string; day: string };
type Then = { day: string; today: string; first: string | null; gone: Line[]; added: Line[]; moved: Moved[]; started: Started[]; journal: string[]; more?: Record<string, number> };

const MONTHS = 12;
const pad = (n: number) => String(n).padStart(2, '0');
const iso = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dayText = (d: string, year = true) => fmt.date(d + 'T12:00', { day: 'numeric', month: 'short', ...(year && { year: 'numeric' }) }) || d; // noon keeps a day off a time-zone edge

/** The last day of each of the 12 months before this one, newest first. */
function monthEnds(): { value: string; label: string }[] {
  const now = new Date();
  return Array.from({ length: MONTHS }, (_, i) => {
    const end = new Date(now.getFullYear(), now.getMonth() - i, 0);
    return { value: iso(end), label: fmt.date(iso(end) + 'T12:00', { month: 'short', year: 'numeric' }) || iso(end) };
  });
}

function Section({ title, more, children }: { title: string; more?: number; children: ReactNode }) {
  return (
    <div className="abt-then-sec">
      <h3 className="abt-then-h">{title}</h3>
      <ul className="abt-then-list">{children}</ul>
      {!!more && <p className="abt-then-meta t-label">{t('… and {n} more', { n: more })}</p>}
    </div>
  );
}

const Text = ({ children }: { children: string }) => <span data-user-content>{children}</span>;

function Result({ r }: { r: Then }) {
  const known = r.first !== null && r.first <= r.day;
  const none = !(r.gone.length || r.added.length || r.moved.length || r.started.length || r.journal.length);
  return (
    <>
      <p className="abt-then-lead">{t('You on {then}, and now ({now}).', { then: dayText(r.day), now: dayText(r.today) })}</p>
      {!known && <p className="abt-help">{t('Keepfold did not know you yet on that day.')}</p>}
      {known && none && <Empty kind="none">{t('Nothing changed since then.')}</Empty>}
      {!!r.gone.length && (
        <Section title={t('Held then, gone now')} more={r.more?.gone}>
          {r.gone.map((g) => (
            <li key={g.id}>
              <Text>{g.text}</Text>
              <div className="abt-then-meta t-label">{t('until {day}', { day: dayText(g.until ?? r.day) })}</div>
              {g.now && <div className="abt-then-now"><span className="abt-then-meta t-label">{t('Now')}</span> <Text>{g.now}</Text></div>}
            </li>
          ))}
        </Section>
      )}
      {!!r.added.length && (
        <Section title={t('Added since')} more={r.more?.added}>
          {r.added.map((a) => <li key={a.id}><Text>{a.text}</Text><div className="abt-then-meta t-label">{t('since {day}', { day: dayText(a.since ?? r.today) })}</div></li>)}
        </Section>
      )}
      {!!r.moved.length && (
        <Section title={t('Concepts that moved')} more={r.more?.moved}>
          {r.moved.map((m) => (
            <li key={m.id}><Text>{m.title}</Text><div className="abt-then-meta t-label">{t('{then} to {now}', { then: STATE_WORD[m.then] ?? m.then, now: STATE_WORD[m.now] ?? m.now })}</div></li>
          ))}
        </Section>
      )}
      {!!r.started.length && (
        <Section title={t('Started since')} more={r.more?.started}>
          {r.started.map((s) => <li key={s.id}><Text>{s.title}</Text><div className="abt-then-meta t-label">{s.kind === 'track' ? t('Track') : t('Project')}, {dayText(s.day)}</div></li>)}
        </Section>
      )}
      {!!r.journal.length && (
        <Section title={t('Your journal that day')}>
          {r.journal.map((j, i) => <li key={i}><Text>{j}</Text></li>)}
        </Section>
      )}
    </>
  );
}

export function ThenAndNow() {
  const [day, setDay] = useState<string | null>(null);
  const [r, setR] = useState<Then | null>(null);
  const [err, setErr] = useState('');
  const [waiting, setWaiting] = useState(false);
  const months = monthEnds();
  const today = iso(new Date());
  useEffect(() => {
    if (!day) return;
    let live = true;
    setErr('');
    setWaiting(true);
    api<Then>('/api/then?day=' + encodeURIComponent(day))
      .then((x) => live && setR(x), (e: Error) => live && (setR(null), setErr(e.message)))
      .finally(() => live && setWaiting(false));
    return () => { live = false; };
  }, [day]);
  return (
    <Panel title={t('Then and now')} id="about-then">
      <p className="abt-help">{t('Pick a day to see what changed in you since then. Private pages are never shown.')}</p>
      <div className="abt-chips">
        <Choices kind="many" label={t('Month ends')} value={day ? [day] : []} onToggle={(v, on) => on && setDay(v)}
          options={months.map((m) => ({ value: m.value, label: m.label, id: 'about-then-' + m.value }))} />
      </div>
      <div className="abt-chips abt-then-pick">
        <label htmlFor="about-then-day">{t('Or a day')}</label>
        <Input id="about-then-day" type="date" max={today} value={day ?? ''} onChange={(e) => e.target.value && setDay(e.target.value)} />
      </div>
      <div className="abt-then-out" aria-live="polite" aria-busy={waiting}>
        {waiting && <p className="abt-help">{t('Looking back…')}</p>}
        {err && <p className="abt-help" role="alert">{err}</p>}
        {r && !waiting && !err && <Result r={r} />}
      </div>
    </Panel>
  );
}
