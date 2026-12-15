import { Children, cloneElement, isValidElement, type ReactElement, type ReactNode } from 'react';
import { Board } from '../../Board';
import { t } from '../../i18n';
import { CopyAct } from './ui';
import { greeting } from '../Header';
import { keymap } from '../keys';
import { LIVE } from '../mode';
import { md } from '../md';
import { useSections } from '../route';
import { readerBus } from '../reader/bus';
import { TITLES } from '../sections';
import { useHome } from './ctx';

const SAY: Record<string, string> = {
  home: t('what is due today, what is coming, open loops and what changed this week'),
  brain: t('every page as a point in a 3D brain, one region per topic; also the 2D concept map and its list'),
  library: t('every page as a sortable timetable, with presets, topics and tags'),
  you: t('what Keepfold knows about you, lines waiting for your yes, and your me/ pages'),
  timeline: t('pages by the day they were written, month by month'),
  ideas: t('open loops, decisions to revisit, ideas coming back and recent notes'),
  study: t('your study plans, learning states, the plan, readiness for tests, mistakes and weekly answers'),
  help: t('this page'),
};
const SAVING = [
  t('The first message of a chat primes it with what Keepfold knows about the topic.'),
  t('Durable things (facts, sources, decisions, insights, results) are saved as they come up, and each save is announced.'),
  t('Lines about you wait for your yes before a chat relies on them.'),
  t('/keepfold save is the safety net for very long chats.'),
  t("Every chat's changes can be undone: keepfold undo <session>."),
];

const textOf = (n: ReactNode): string => (typeof n === 'string' ? n : Array.isArray(n) ? n.map(textOf).join('') : isValidElement(n) ? textOf((n.props as { children?: ReactNode }).children) : '');

// Every `/keepfold ...` code in a table cell gets a Copy button beside it, as the Markdown renders it.
function withCopy(n: ReactNode, inCell = false): ReactNode {
  if (!isValidElement(n)) return n;
  const e = n as ReactElement<{ children?: ReactNode }>;
  if (inCell && e.type === 'code') {
    const cmd = textOf(e).trim();
    if (/^\/?keepfold\b/.test(cmd)) return <span className="copycell">{e}<CopyAct text={cmd} label={t('Copy {cmd}', { cmd })} /></span>;
  }
  const kids = e.props.children;
  if (kids == null) return e;
  return cloneElement(e, undefined, ...Children.toArray(kids).map((k) => withCopy(k, inCell || e.type === 'td')));
}

const EMPTY = t('Run /keepfold help in Claude for every command.');

export default function Help() {
  const home = useHome();
  const sections = useSections();
  if (!home) return null;
  const h = home.help || {};
  const byId = new Map(home.pages.map((p) => [p.id, p]));
  const opts = { resolve: (id: string) => byId.get(id) ?? null, onOpen: (id: string) => readerBus.open(id) };
  const src = h.commands_md || '', cut = src.indexOf('\n---'); // the lines above are for Claude
  return (
    <div className="help">
      <div className="prose">
        <p>{t('{greeting}. Here is everything Keepfold can do.', { greeting: greeting(home.owner?.name ?? '') })}</p>
        <p className="muted">{t('This page is read-only: buttons copy a command to paste into Claude; Claude does every write.')}</p>
        {LIVE && <p>{t('New to Keepfold?')} <a href="/manage#welcome">{t('Show the welcome guide')}</a></p>}
      </div>
      <h2>{t('Commands')}</h2>
      {src ? <div className="md help-cmds" data-user-content>{md(cut >= 0 ? src.slice(cut + 4) : src, opts).map((n) => withCopy(n))}</div> : <p className="hempty">{EMPTY}</p>}
      <h2>{t('How saving works')}</h2>
      <ul className="prose">{SAVING.map((s) => <li key={s}>{s}</li>)}</ul>
      <h2>{t('The names')}</h2>
      {h.glossary_md ? <div className="md" data-user-content>{md(h.glossary_md, opts)}</div> : <p className="hempty">{EMPTY}</p>}
      <h2>{t('This dashboard')}</h2>
      <Board id="b-sections" title={t('Sections')}>
        <table className="help-sections">
          <tbody>
            {sections.map((s, i) => (
              <tr key={s}>
                <th scope="row"><kbd>{i + 1}</kbd> {TITLES[s]}</th>
                <td>{SAY[s]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Board>
      <h3>{t('Keyboard')}</h3>
      <ul className="prose">{keymap(sections.length).map((x, i) => <li key={i}><kbd>{x.k}</kbd> {x.t}</li>)}</ul>
    </div>
  );
}
