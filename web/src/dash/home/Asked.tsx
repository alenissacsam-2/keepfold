import { useEffect, useState } from 'react';
import { t } from '../../i18n';
import { dapi } from '../api';
import { readerBus } from '../reader/bus';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { clock, initials, since } from './words';

/* eslint-disable @typescript-eslint/no-explicit-any */
type Ask = { client: string; ts: string; titles: { id: string; title: string }[]; n: number };
const SHOWN = 2, CHIPS = 3, HEALTH = 4;

/** An app's name as a person says it: the raw client ids a tool reports ("local-agent-mode-keepfold", "claude_code") get a plain name; a name already spoken ("Claude Code") stays. */
export function appName(raw: string): string {
  const id = raw.trim();
  if (/^local-agent-mode/i.test(id)) return t('Keepfold local agent');
  if (!/[-_]/.test(id)) return id || t('An AI app');
  const words = id.split(/[-_]+/).filter(Boolean).map((w) => w[0].toUpperCase() + w.slice(1));
  return words.join(' ');
}
/** The hue index (0 to 3) of an app's monogram: it follows the name, so an app keeps its colour. */
const hueOf = (name: string) => Array.from(name).reduce((a, c) => a + c.codePointAt(0)!, 0) % 4;

/** What the AI apps asked Keepfold for lately, from the X-ray (GET /api/xray): per app its newest call that served pages. Ids and titles only:
 *  the question itself is never kept. A page the dashboard does not show (a private one while it is locked) is counted but not named. */
export function asksOf(x: any, known: (id: string) => boolean): Ask[] {
  return ((x?.clients ?? []) as any[]).flatMap((c) => {
    const call = ((c.calls ?? []) as any[]).find((k) => typeof k.ts === 'string' && (k.served ?? []).some((b: any) => (b.items ?? []).length));
    if (!call) return [];
    const items = ((call.served as any[]).flatMap((b) => b.items ?? [])).filter((i) => i && typeof i.id === 'string');
    const seen = new Set<string>();
    const titles = items.filter((i) => known(i.id) && !seen.has(i.id) && seen.add(i.id)).map((i) => ({ id: i.id as string, title: String(i.title ?? i.id) }));
    return [{ client: String(c.client ?? ''), ts: call.ts as string, titles, n: items.length }];
  }).sort((a, b) => (a.ts < b.ts ? 1 : -1));
}

// AI activity: the latest question an AI app put to Keepfold and the pages it was given, and when each connected app last got a handoff. Live only (the X-ray is the app's); read again when the tab shows.
export default function Asked() {
  const { byId, studies } = useCtx();
  const arrive = useArrive();
  const [asks, setAsks] = useState<Ask[] | null>(null);
  useEffect(() => {
    let dead = false;
    const look = () => { if (!document.hidden) dapi('/api/xray').then((x) => { if (!dead) setAsks(asksOf(x, (id) => byId.has(id))); }, () => {}); };
    look();
    document.addEventListener('visibilitychange', look);
    return () => { dead = true; document.removeEventListener('visibilitychange', look); };
  }, [byId]);
  if (studies && !asks?.length) return null; // the student's Home shows no empty box (and none while the answer is on its way)
  const shown = (asks ?? []).slice(0, SHOWN);
  return (
    <MTile as="section" className="hm-asked" aria-labelledby="asked-h" aria-busy={!asks || undefined} {...arrive}>
      <div className="hm-kept-head">
        <h2 id="asked-h" className="t-label">{t('AI activity')}</h2>
        <a className="t-label hm-muted" href="/manage#xray">{t('What AI apps were told')}</a>
      </div>
      {asks && asks.length === 0 && <p className="hm-soft">{t('No AI app has asked Keepfold anything yet.')} <a href="/manage#connect">{t('Connect an AI app')}</a></p>}
      <div className="hm-asks">
        {shown.map((a) => {
          const name = appName(a.client);
          return (
            <article key={a.client + a.ts} className="hm-ask">
              <span className="hm-ai" data-i={hueOf(name)} aria-hidden="true">{initials(name)}</span>
              <div>
                <p className="t-label">{t('{client} asked, {time}', { client: name, time: clock(a.ts) })}</p>
                <p className="t-title hm-ask-t">{t('Read {n} of your notes', { n: a.n })}</p>
                <ul className="hm-chips">
                  {a.titles.slice(0, CHIPS).map((p) => <li key={p.id}><button type="button" data-user-content onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{p.title}</button></li>)}
                  {a.titles.length > CHIPS && <li><span>{t('+{n}', { n: a.titles.length - CHIPS })}</span></li>}
                </ul>
              </div>
            </article>
          );
        })}
      </div>
      {(asks?.length ?? 0) > 0 && (
        <ul className="hm-health" aria-label={t('Last handoff per app')}>
          {asks!.slice(0, HEALTH).map((a) => <li key={a.client}>{t('{app} · {ago}', { app: appName(a.client), ago: since(a.ts) })}</li>)}
        </ul>
      )}
    </MTile>
  );
}
