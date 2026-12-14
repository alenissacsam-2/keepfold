import { useRef } from 'react';
import { Board } from '../../Board';
import { t, tn } from '../../i18n';
import { BoardList, KIND_WORD } from '../home/Boards';
import { CtxProvider, useCtx, useHome } from '../home/ctx';
import { fmtDay, fmtMonth, isDay, loopPrompt } from '../home/model';
import { DashRow } from '../home/ui';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The Ideas tab (R24): open loops by kind, decisions to revisit, what comes back, recent ideas. It calls no API.
// The kind of a loop is its group heading (no code chips); an overdue loop gets no colour.
const Bits = ({ bits }: { bits: (string | false | null | undefined)[] }) => (
  <>{bits.filter(Boolean).map((b, i) => <span key={i} className="sub-bit tabular">{b}</span>)}</>
);
const TYPES: [string, string][] = [['commitment', t('Commitments')], ['question', t('Questions')], ['idea', t('Ideas')]];
const dateOf = (p: any) => p.date || p.updated;

function LoopRow({ l }: { l: any }) {
  return (
    <DashRow id={l.id} title={l.title} brainId={l.id} prompt={loopPrompt(l.id)}
      sub={<Bits bits={[l.created && t('Since {day}', { day: fmtDay(l.created) }), l.due && t('Due {day}', { day: fmtDay(l.due) }), l.summary]} />} />
  );
}

function Loops() {
  const loops = (useCtx().home.loops || []) as any[];
  const known = new Set(TYPES.map((ty) => ty[0]));
  const had = useRef(false);
  if (loops.length) had.current = true;
  return (
    <Board id="bi-loops" title={t('Open loops')} note={tn(loops.length, '{n} open loop', '{n} open loops')}>
      {!loops.length && <p className="hempty">{had.current ? t('All loops closed. Nothing open now.') : t("No open loops. Say 'remind me to…' in any Claude chat.")}</p>}
      {[...TYPES, ['', t('Other')] as [string, string]].map(([ty, word]) => {
        const ls = loops.filter((l) => (ty ? l.loop_type === ty : !known.has(l.loop_type)));
        return ls.length ? (
          <div key={word}>
            <h3 className="id-grp">{word}</h3>
            {ls.map((l) => <LoopRow key={l.id} l={l} />)}
          </div>
        ) : null;
      })}
    </Board>
  );
}

function Body() {
  const { home, byId, today } = useCtx();
  const follow = ((home.follow_ups || []) as any[]).map((f) => (
    <DashRow key={f.id} id={f.id} title={f.title} brainId={f.id} prompt={loopPrompt(f.id)} sub={<Bits bits={[t('Revisit on {day}', { day: fmtDay(f.review_on) })]} />} />
  ));
  const back = ((home.resurface || []) as any[]).map((r) => {
    const p = byId.get(r.id), d = p && dateOf(p);
    return <DashRow key={r.id} id={r.id} title={r.title} brainId={r.id} prompt={`/keepfold about ${r.id}`} sub={<Bits bits={[isDay(d) && t('From {month}', { month: fmtMonth(d) }), r.summary]} />} />;
  });
  const since = new Date(Date.UTC(+today.slice(0, 4), +today.slice(5, 7) - 1, +today.slice(8, 10)) - 30 * 864e5).toISOString().slice(0, 10);
  const ideas = home.pages
    .filter((p) => p.kind === 'note' && ((p.tags || []).includes('idea') || ['fleeting', 'permanent'].includes(String(p.props?.note_type || ''))) && String(dateOf(p) || '') >= since)
    .sort((a, b) => String(dateOf(b) || '').localeCompare(String(dateOf(a) || '')));
  return (
    <div className="ideas">
      <div className="ideas-grid">
        <Loops />
        <BoardList id="bi-follow" title={t('Decisions to revisit')} rows={follow} cap={1e9} cleared={t('No decisions left to revisit.')}
          empty={t('No decisions waiting for a second look. A decision with a review date shows up here when it is due.')} />
        <BoardList id="bi-back" title={t('Back on your mind')} rows={back} cap={1e9} cleared={t('That was the last one for today.')}
          empty={t('Nothing coming back today. Old ideas and decisions return here when they are due another look.')} />
      </div>
      <h2 className="id-h">{t('Recent ideas')}</h2>
      <Board id="bi-recent" title={t('Notes from the last 30 days')} note={tn(ideas.length, '{n} note', '{n} notes')}>
        {!ideas.length && <p className="hempty">{t('No new ideas in the last 30 days. Say "note this idea" in any Claude chat.')}</p>}
        {ideas.map((p) => (
          <DashRow key={p.id} id={p.id} title={p.title} brainId={p.id} prompt={`/keepfold about ${p.id}`}
            sub={<Bits bits={[fmtDay(dateOf(p)), p.summary || KIND_WORD[p.kind]]} />} />
        ))}
      </Board>
    </div>
  );
}

export default function Ideas() {
  const home = useHome();
  return home ? <CtxProvider home={home}><Body /></CtxProvider> : null;
}
