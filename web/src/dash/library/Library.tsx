import { Toggle } from '@base-ui/react/toggle';
import { ToggleGroup } from '@base-ui/react/toggle-group';
import { useEffect, useMemo, useRef } from 'react';
import Button from '../../Button';
import Mascot from '../../Mascot';
import { useStore } from '../../store';
import { langOf, t } from '../../i18n';
import { brainBus } from '../brainBus';
import { State } from '../../Board';
import { STATES, dateOf, fmtFull, modelOf, stateOf, stateWord } from '../brain/model';
import { MON as MONTHS, STATE_SHAPE, fmtDay, regionColor } from '../home/model';
import { TopicDot } from '../home/ui';
import { readerBus, rd } from '../reader/bus';
import { search, kindWord } from '../search';
import { dash, type Page } from '../store';
import { inPreset, lib, PRESETS, STEP, type Sort } from './lib';

const SORTS: [Sort, string, string, 'ascending' | 'descending'][] = [
  ['date', t('Date'), t('Newest date first'), 'descending'], ['updated', t('Updated'), t('Recently updated first'), 'descending'], ['title', t('Title'), t('Title A to Z'), 'ascending'],
];
const n = (v: number) => v.toLocaleString('en');
// the index's group of a row: the first letter of the title when sorted by title, else the month of the date; the row that starts a group carries data-g
const gkey = (p: Page, sort: Sort) => (sort === 'title' ? (String(p.title).trim()[0] ?? '#').toUpperCase() : (sort === 'updated' ? String(p.updated ?? '') : dateOf(p)).slice(0, 7) || '-');
const key = (s: Sort) => (s === 'updated' ? (p: Page) => String(p.updated ?? '') : s === 'date' ? dateOf : null);

function sorted(rows: Page[], s: Sort): Page[] {
  const k = key(s);
  return rows.slice().sort(k
    ? (a, b) => { const x = k(a), y = k(b); return x < y ? 1 : x > y ? -1 : String(a.title).localeCompare(String(b.title)); }
    : (a, b) => String(a.title).localeCompare(String(b.title)));
}

function Topic({ id }: { id?: string | null }) {
  const { home } = useStore(dash);
  const c = home && home.clusters?.find((x) => x.id === id);
  if (!home || !c) return <><span aria-hidden="true">—</span><span className="visually-hidden">{t('No topic')}</span></>;
  return (
    <button type="button" className="chip lib-topic" aria-label={t('Filter by topic: {topic}', { topic: c.title })} onClick={() => lib.set({ lobe: c.id, shown: STEP })}>
      <TopicDot color={regionColor(home, c.id)} />{c.title}
    </button>
  );
}

function Filters({ total, shown, cut }: { total: number; shown: number; cut: boolean }) {
  const l = useStore(lib);
  const { home } = useStore(dash);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (!home) return null;
  const lobes = (home.clusters ?? []).filter((c) => (c as { count?: number }).count);
  const lobe = home.clusters?.find((c) => c.id === l.lobe);
  const flush = (v: string) => { clearTimeout(timer.current); lib.set({ q: v.trim(), shown: STEP }); };
  return (
    <div className="lib-filters">
      <div className="lib-search">
        <label htmlFor="lq">{t('Search titles, summaries and text')}</label>
        <input id="lq" type="search" autoComplete="off" value={l.box}
          onChange={(e) => {
            const v = e.target.value;
            lib.set({ box: v });
            clearTimeout(timer.current);
            timer.current = window.setTimeout(() => flush(v), 160);
          }}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); flush(e.currentTarget.value); } }} />
      </div>
      <div className="lib-search">
        <label htmlFor="llobe">{t('Topic')}</label>
        <select id="llobe" value={l.lobe} disabled={!lobes.length} onChange={(e) => lib.set({ lobe: e.target.value, shown: STEP })}>
          <option value="">{t('All topics')}</option>
          {lobes.map((c) => <option key={c.id} value={c.id}>{`${c.title} (${(c as { count?: number }).count})`}</option>)}
        </select>
      </div>
      <ToggleGroup className="lib-presets" id="lpresets" aria-label={t('Show')} value={[l.preset]}
        onValueChange={(v) => { if (v[0]) lib.set({ preset: v[0], shown: STEP }); }}>
        {PRESETS.map(([k, w]) => <Toggle key={k} value={k} className="chip" data-k={k}>{w}</Toggle>)}
      </ToggleGroup>
      {(l.tag || lobe) && (
        <div className="lib-chips">
          {l.tag && (
            <span className="lib-chip" id="ltag"><span className="chip">#{l.tag}</span>
              <button type="button" className="linkbtn" onClick={() => lib.set({ tag: '', shown: STEP })}>{t('Clear tag')}</button></span>
          )}
          {lobe && (
            <span className="lib-chip" id="llobe-chip"><span className="chip">{t('Filtered by {topic}', { topic: lobe.title })}</span>
              <button type="button" className="linkbtn" onClick={() => lib.set({ lobe: '', shown: STEP })}>{t('Clear topic filter')}</button></span>
          )}
        </div>
      )}
      <p className="lib-count tabular" id="lcount" role="status">{cut ? t('{shown} of {total} pages, showing the first {first}', { shown: n(shown), total: n(total), first: n(l.shown) }) : t('{shown} of {total} pages', { shown: n(shown), total: n(total) })}</p>
    </div>
  );
}

// The ranked key: the five learning states, each a glyph and a word with the count of concept pages in what is listed; a state with none is left out.
function Key({ rows }: { rows: Page[] }) {
  const { home } = useStore(dash);
  const m = home ? modelOf(home) : null;
  if (!m) return null;
  const n: Record<string, number> = {};
  for (const p of rows) { const s = stateOf(m, p.id); if (s && s in STATE_SHAPE) n[s] = (n[s] ?? 0) + 1; }
  const on = STATES.filter((s) => n[s]);
  if (!on.length) return null;
  return (
    <p className="lib-key tabular" id="lkey">
      <span>{t('Key')}</span>
      {on.map((s) => <span key={s} className="lib-key-i"><State s={STATE_SHAPE[s]} word={stateWord(s)} /> <b>{n[s]}</b></span>)}
    </p>
  );
}

// A jump index on the right edge: one button per group, scrolling to the row that starts it. Plain buttons, no scroll watching.
function GroupIndex({ rows, sort }: { rows: Page[]; sort: Sort }) {
  const keys: string[] = [];
  for (const p of rows) { const g = gkey(p, sort); if (keys[keys.length - 1] !== g) keys.push(g); }
  if (keys.length < 4) return null;
  const word = (g: string) => (sort === 'title' ? g : /^\d{4}-\d\d$/.test(g) ? `${MONTHS[+g.slice(5) - 1]} ${g.slice(2, 4)}` : g);
  return (
    <nav className="lib-index" aria-label={sort === 'title' ? t('Jump to a letter') : t('Jump to a month')}>
      {keys.slice(0, 48).map((g) => (
        <button key={g} type="button" onClick={() => document.querySelector(`#ltable tr[data-g="${CSS.escape(g)}"]`)?.scrollIntoView({ block: 'start', behavior: 'instant' })}>{word(g)}</button>
      ))}
    </nav>
  );
}

export default function Library() {
  const { home } = useStore(dash);
  const l = useStore(lib);
  const open = useStore(rd).id != null;
  const m = home ? modelOf(home) : null;
  const rows = useMemo(() => {
    if (!home) return [];
    const hits = l.q ? new Set(search(home, l.q).map((h) => h.h.p.id)) : null;
    return sorted(home.pages.filter((p) => inPreset(p, l.preset) && (!l.lobe || p.cluster === l.lobe)
      && (!l.tag || ((p.tags ?? []) as string[]).includes(l.tag)) && (!hits || hits.has(p.id))), l.sort);
  }, [home, l.q, l.preset, l.lobe, l.tag, l.sort]);
  if (!home || !m) return null;
  const all = home.pages.length, cut = rows.length > l.shown;
  const empty = !rows.length;
  return (
    <div className={`library${open ? ' lib-docked' : ''}`}>
      <Filters total={all} shown={rows.length} cut={cut} />
      <Key rows={rows} />
      {empty ? (
        <div className="lib-empty">
          <span className="hmood" aria-hidden="true"><Mascot state={all ? 'recall' : 'wake'} size={40} /></span>
          <p>{!all ? t('No pages yet. Import your chats or notes, or save something from a Claude chat.') : l.q ? t('No pages match "{q}". Clear the search to see more.', { q: l.q }) : t('No pages match. Clear the preset, topic or tag to see more.')}</p>
          {l.q && <Button onClick={() => lib.set({ box: '', q: '', shown: STEP })}>{t('Clear search')}</Button>}
          {all > 0 && (l.preset !== 'all' || l.lobe || l.tag) && <Button onClick={() => lib.set({ box: '', q: '', preset: 'all', lobe: '', tag: '', shown: STEP })}>{t('Clear all filters')}</Button>}
        </div>
      ) : (
        <>
          <GroupIndex rows={rows.slice(0, l.shown)} sort={l.sort} />
          <div className="lib-table" id="ltable">
            <table>
              <caption className="visually-hidden">{t('Pages')}</caption>
              <thead>
                <tr>
                  {[[t('Date'), 'date'], [t('Title'), 'title'], [t('Kind')], [t('Topic')], [t('Source')], [t('Updated'), 'updated']].map(([w, s]) => {
                    const sort = SORTS.find((x) => x[0] === s), on = l.sort === s;
                    return (
                      <th key={w} scope="col" aria-sort={on && sort ? sort[3] : undefined}>
                        {sort ? <button type="button" className="lib-sort" aria-label={sort[2]} onClick={() => { if (!on) lib.set({ sort: sort[0] }); }}>{w}</button> : w}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, l.shown).map((p, i, a) => {
                  const d = dateOf(p), g = gkey(p, l.sort), start = i === 0 || gkey(a[i - 1], l.sort) !== g;
                  return (
                    <tr key={p.id} data-g={start ? g : undefined} onPointerEnter={() => brainBus.hover(p.id)} onPointerLeave={() => brainBus.hover(null)}
                      onFocus={() => brainBus.hover(p.id)} onBlur={() => brainBus.hover(null)}>
                      <td className="lib-date tabular">{d ? fmtFull(d) : ''}</td>
                      <td className="lib-ttl">
                        <button type="button" className="linkbtn" lang={langOf(String(p.title))} onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{p.title}</button>
                        {p.summary && <span className="lib-sum" lang={langOf(String(p.summary))}>{String(p.summary)}</span>}
                      </td>
                      <td>{kindWord(String(p.kind))}</td>
                      <td><Topic id={p.cluster} /></td>
                      <td>{p.source ? String(p.source) : ''}</td>
                      <td className="lib-date tabular">{fmtDay(p.updated)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {cut && <div className="lib-more"><Button id="lmore" variant="secondary" onClick={() => lib.set({ shown: l.shown + STEP })}>{t('Show {n} more', { n: String(STEP) })}</Button><span className="muted tabular">{t('{n} more', { n: n(rows.length - l.shown) })}</span></div>}
        </>
      )}
    </div>
  );
}
