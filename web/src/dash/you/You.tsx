import { ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { copyText } from '../copy';
import { md } from '../md';
import { t, tn } from '../../i18n';
import { fmtDay } from '../home/model';
import { CtxProvider, useCtx, useHome } from '../home/ctx';
import { DashRow, Empty, Foot, IconAct, PageLink } from '../home/ui';
import { readerBus } from '../reader/bus';
import MindMirror from './MindMirror';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The You tab (R22): what Keepfold knows about you. It calls no API; every line below is a fold over
// the home data, and note text is rendered as text (the only Markdown path is md(), for a me/ page body).
const GUESS_TIP = t('A guess Keepfold made: not confirmed by you');
// label, the tiers that count, and the words an assistive reader hears (today's)
const TIERS: [string, string[], string][] = [
  [t('You confirmed'), ['confirmed', 'typed', 'legacy'], t('you confirmed')],
  [t('A chat relayed (ask)'), ['agent'], t('a chat relayed (ask)')],
  [t('A chat saved (ask)'), ['exposed'], t('a chat saved (ask)')],
];

// A flat sheet with its corner folded down: a guess is a sheet not yet unfolded by your yes.
function GuessChip() {
  return (
    <span className="chip-guess" role="img" aria-label={GUESS_TIP} title={GUESS_TIP}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
        <path d="M2 1H7.5L10 3.5V11H2Z M7.5 1V3.5H10" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
      </svg>
      {t('Guess')}
    </span>
  );
}

function Waiting({ items }: { items: any[] }) {
  return (
    <Board id="b-wait" title={t('Waiting for your yes')} action={<Button onClick={() => void copyText('/keepfold reflect')}>{t('Copy {cmd}', { cmd: '/keepfold reflect' })}</Button>}>
      {!items.length && <Empty>{t('Nothing waiting. Lines a chat proposes about you wait here for your yes.')}</Empty>}
      {items.map((u, i) => (
        <div className="brow" key={i}>
          <div className="brow-t">
            <div className="brow-line"><span className="brow-ttl">{String(u.text)}</span><GuessChip /></div>
            <span className="brow-sub">{u.since ? t('Proposed {day}', { day: fmtDay(u.since) }) : t('In inbox.md')}</span>
          </div>
        </div>
      ))}
      <Foot>{t('Copy {cmd} and paste it into Claude to go through them.', { cmd: '/keepfold reflect' })}</Foot>
    </Board>
  );
}

const sum = (tiers: any, keys: string[]) => keys.reduce((a, k) => a + ((tiers || {})[k] || 0), 0);

function Knows({ pages }: { pages: any[] }) {
  const { byId } = useCtx();
  const max = Math.max(1, ...pages.filter((p) => !p.private).flatMap((p) => TIERS.map(([, k]) => sum(p.tiers, k))));
  return (
    <Board id="b-know" title={t('How well Keepfold knows you')}>
      {!pages.length && <Empty>{t('No pages about you yet. Tell any Claude chat about yourself.')}</Empty>}
      {pages.map((p) => (
        <div className="krow" key={p.page}>
          <PageLink id={p.page} className="krow-ttl">{byId.get(p.page)?.title ?? p.page}</PageLink>
          {p.private ? <span className="brow-sub">{t('A private page; not shown here.')}</span> : (
            <div className="kbars">
              {TIERS.map(([label, keys, say]) => {
                const v = sum(p.tiers, keys);
                return (
                  <div className="kbar" key={label}>
                    <span className="kbar-l">{label}</span>
                    <span className="kbar-t" role="img" aria-label={t('{n} lines {say}', { n: String(v), say })}>{v > 0 && <span className="kbar-f" style={{ width: `${(v / max) * 100}%` }} />}</span>
                    <span className="kbar-v tabular">{v}</span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ))}
    </Board>
  );
}

function Pages() {
  const { home, byId } = useCtx();
  const me = home.pages.filter((p) => p.kind === 'me').sort((a, b) => (a.id === 'profile' ? -1 : b.id === 'profile' ? 1 : a.title.localeCompare(b.title)));
  const [beside, setBeside] = useState<string | null>(null); // stays across a live update; a page that went falls back to the first
  const cur = me.find((p) => p.id === beside) ?? me.find((p) => p.id === 'profile') ?? me[0];
  return (
    <div className="you-pair">
      <Board id="b-about" title={t('About you')} note={tn(me.length, '{n} page', '{n} pages')}>
        {!me.length && <Empty>{t('No me/ pages yet. Tell any Claude chat about yourself.')}</Empty>}
        {me.map((p) => (
          <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || ''} prompt={`/keepfold about ${p.id}`} brainId={p.id}
            right={(
              <IconAct label={t('Show {title} beside the list', { title: p.title })} pressed={cur?.id === p.id} onClick={() => setBeside(p.id)}>
                <ChevronRight size={20} strokeWidth={1.75} aria-hidden="true" />
              </IconAct>
            )} />
        ))}
      </Board>
      <Board id="b-profile" title={t('Profile')} note={cur?.title ? <span data-user-content>{cur.title}</span> : undefined}>
        {cur ? (
          <div className="md me-view" data-user-content>{md(String(cur.body ?? ''), { resolve: (id) => byId.get(id) ?? null, onOpen: (id: string) => readerBus.open(id) })}</div>
        ) : <Empty>{t('No profile yet. Tell any Claude chat about yourself.')}</Empty>}
      </Board>
    </div>
  );
}

function YouBody() {
  const { home } = useCtx();
  const you = home.you ?? {};
  const know = you.know ?? { pages: [], total: { tiers: {} } };
  const pagesWith = (know.pages as any[]).filter((p) => !p.private && p.live).length;
  const pats = home.pages.filter((p) => (p.tags || []).includes('patterns')).slice(0, 50);
  return (
    <div className="you">
      <p className="muted you-lead">{t('Keepfold has {lines} about you across {pages}.', { lines: tn(sum(know.total?.tiers, TIERS[0][1]), '{n} confirmed line', '{n} confirmed lines'), pages: tn(pagesWith, '{n} page', '{n} pages') })}</p>
      <div className="you-grid">
        <Waiting items={you.unconfirmed ?? []} />
        <Knows pages={know.pages as any[]} />
      </div>
      <h2 className="you-h">{t('How your mind changed')}</h2>
      <MindMirror chains={you.changes ?? []} />
      <h2 className="you-h">{t('Your pages')}</h2>
      <Pages />
      <h2 className="you-h">{t('Patterns')}</h2>
      <Board id="b-patterns" title={t('Patterns Keepfold has noticed')}>
        {!pats.length && <Empty>{t('No pattern notes yet. Ask a Claude chat to look for patterns in your imports.')}</Empty>}
        {pats.map((p) => <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || ''} brainId={p.id} />)}
      </Board>
    </div>
  );
}

export default function You() {
  const home = useHome();
  return home ? <CtxProvider home={home}><YouBody /></CtxProvider> : null;
}
