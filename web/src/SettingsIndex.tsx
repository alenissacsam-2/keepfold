import { ChevronRight, Power } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Icon, Tile } from './kit';
import { Button } from './settings/ui';
import HelpPanel from './settings/Help';
import { t, tn } from './i18n';
import { daysAgo } from './ago';
import { quit } from './actions';
import { api, embedded } from './api';
import { confirmDialog } from './feedback';
import { show } from './route';
import { META, SUBS, type SectionId } from './sections';
import { EDITIONS, app } from './state';
import { useStore } from './store';
import './settings/settings.css';

/* The Vault & Settings home: a row for each sub-page, grouped (no group of one row), each with one line from what the app reports
   now (the same answers the pages read, asked once here and never shown as a failure: a page whose answer is missing just shows no
   line). The row reserves the line, so an answer that comes later moves nothing. Then Help and Quit. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;
const GROUPS: { name: () => string; ids: SectionId[] }[] = [
  { name: () => t('Your notes'), ids: ['vault', 'setup', 'about', 'browse'] },
  { name: () => t('AI apps'), ids: ['connect', 'xray', 'llm'] },
  { name: () => t('This computer'), ids: ['appearance', 'routines', 'devices', 'phone', 'status', 'business'] },
];

/** A moment in the owner's own words and clock: "today 20:47", "yesterday", a date; a stamp it cannot read stays as the app sent it. */
const when = (ts: string) => {
  const day = daysAgo(ts);
  if (!day) return ts;
  return day === t('today') ? t('today {time}', { time: new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }) : day;
};

const BIZ: Record<string, () => string> = { server: () => t('Set up'), joined: () => t('Joined'), solo: () => t('Chosen') };

/** The one line of each page, from its answer (undefined: no line). */
const LINES: Partial<Record<SectionId, (d: Any) => string | undefined>> = {
  vault: (d) => (d.ok ? tn(Number(d.notes ?? 0), '{n} note', '{n} notes') : t('No notes folder yet')),
  setup: (d) => {
    const on = (d.connect ?? []).filter((a: Any) => a.connected).length;
    const done: Record<string, unknown> = { vault: d.vault?.done, embed: d.embed?.done, connect: on > 0, history: d.history?.done || Object.values(d.imports ?? {}).some((x: Any) => x.count), llm: d.test?.done };
    const order: string[] = d.order ?? ['vault', 'connect', 'embed', 'history', 'llm'];
    return t('{n} of {total} done', { n: String(order.filter((k) => done[k]).length), total: String(order.length + 1) });
  },
  about: (d) => EDITIONS.find((x) => x[0] === d.edition)?.[1],
  connect: (d) => t('{found} found, {on} connected', { found: (d.targets ?? []).filter((a: Any) => a.detected).length, on: (d.targets ?? []).filter((a: Any) => a.connected).length }),
  xray: (d) => tn((d.clients ?? []).reduce((n: number, c: Any) => n + (c.total ?? 0), 0), '{n} call', '{n} calls'),
  llm: (d) => (d.available === false ? t('Not available in this version yet') : d.model ? t('chosen: {model}', { model: d.model }) : t('none chosen')),
  browse: (d) => (d.available === false ? t('Not available in this version yet') : d.history?.imported ? t('last import {date}', { date: when(d.history.imported) }) : t('never imported')),
  appearance: () => t('Theme, language, sound and quick capture key'),
  routines: (d) => ((d.routines ?? []).length ? t('{on} of {total} on', { on: String((d.routines ?? []).filter((r: Any) => r.on && !r.error).length), total: String(d.routines.length) }) : undefined),
  devices: (d) => (d.enrolled ? tn((d.devices ?? []).filter((x: Any) => !x.revoked_at).length, '{n} device', '{n} devices') : t('Not syncing yet')),
  phone: (d) => (d.on ? t('On') : d.token ? t('Off') : t('Not set up')),
  business: (d) => (d.choice ? BIZ[d.choice]?.() : t('Not set up')),
  status: (d) => {
    const n = (d.rows ?? []).filter((r: Any) => r.state === 'warn' || r.state === 'bad').length;
    if (d.update?.ready) return t('Keepfold {version} is ready', { version: d.update.ready.version });
    return n ? tn(n, 'One thing needs you', '{n} things need you') : (d.rows ?? []).length ? t('Everything on this computer is working') : undefined;
  },
};

function useLines(ids: SectionId[]) {
  const [lines, set] = useState<Partial<Record<SectionId, string>>>({});
  useEffect(() => {
    if (embedded()) return undefined; // the snapshot has no server
    let live = true;
    for (const id of ids) {
      api(`/api/${id}`, undefined, false, true).then((d) => { const l = LINES[id]?.(d); if (live && l) set((o) => ({ ...o, [id]: l })); }, () => {});
    }
    return () => { live = false; };
  }, [ids.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  return lines;
}

const askQuit = () => confirmDialog({
  title: t('Stop Keepfold?'), ok: t('Quit'), run: quit,
  body: <p>{t('Running jobs are cancelled; your notes folder is not affected.')}</p>,
});

export default function SettingsIndex() {
  const edition = useStore(app).edition;
  const groups = GROUPS.map((g) => ({ ...g, ids: g.ids.filter((id) => SUBS.includes(id) && (id !== 'business' || edition === 'business')) })).filter((g) => g.ids.length);
  const lines = useLines(groups.flatMap((g) => g.ids));
  const go = (id: SectionId) => (e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    e.preventDefault();
    show(id, true);
  };
  return (
    <section id="s-settings" className="sh">
      {groups.map((g) => (
        <Tile as="section" key={g.name()} aria-label={g.name()} className="sh-group">
          <h2 className="t-label sh-name">{g.name()}</h2>
          <ul>
            {g.ids.map((id) => (
              <li key={id}>
                <a href={`#settings/${id}`} className="sh-link" onClick={go(id)} data-page={id}>
                  <Icon icon={META[id].icon} />
                  <span className="sh-text"><span className="sh-title">{META[id].title}</span><span className="sh-line">{lines[id]}</span></span>
                  <Icon icon={ChevronRight} size={16} />
                </a>
              </li>
            ))}
          </ul>
        </Tile>
      ))}
      <HelpPanel />
      <Tile as="section" aria-label={t('This computer')} className="sh-group sh-me">
        <div className="sh-set"><span className="sh-title">{t('Quit')}</span><Button onClick={askQuit}><Icon icon={Power} size={16} />{t('Quit')}</Button></div>
      </Tile>
    </section>
  );
}
