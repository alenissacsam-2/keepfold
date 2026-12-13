import { ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { copyText } from '../copy';
import { md } from '../md';
import { fmtDay, plural } from '../home/model';
import { CtxProvider, useCtx, useHome } from '../home/ctx';
import { DashRow, Empty, Foot, IconAct, PageLink } from '../home/ui';
import { readerBus } from '../reader/bus';
import MindMirror from './MindMirror';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The You tab (R22): what Keepfold knows about you. It calls no API; every line below is a fold over
// the home data, and note text is rendered as text (the only Markdown path is md(), for a me/ page body).
const GUESS_TIP = 'A guess Keepfold made: not confirmed by you';
// label, the tiers that count, and the words an assistive reader hears (today's)
const TIERS: [string, string[], string][] = [
  ['You confirmed', ['confirmed', 'typed', 'legacy'], 'you confirmed'],
  ['A chat relayed (ask)', ['agent'], 'a chat relayed (ask)'],
  ['A chat saved (ask)', ['exposed'], 'a chat saved (ask)'],
];

// A flat sheet with its corner folded down: a guess is a sheet not yet unfolded by your yes.
function GuessChip() {
  return (
    <span className="chip-guess" role="img" aria-label={GUESS_TIP} title={GUESS_TIP}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
        <path d="M2 1H7.5L10 3.5V11H2Z M7.5 1V3.5H10" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
      </svg>
      Guess
    </span>
  );
}

function Waiting({ items }: { items: any[] }) {
  return (
    <Board id="b-wait" title="Waiting for your yes" action={<Button onClick={() => void copyText('/keepfold reflect')}>Copy /keepfold reflect</Button>}>
      {!items.length && <Empty>Nothing waiting. Lines a chat proposes about you wait here for your yes.</Empty>}
      {items.map((u, i) => (
        <div className="brow" key={i}>
          <div className="brow-t">
            <div className="brow-line"><span className="brow-ttl">{String(u.text)}</span><GuessChip /></div>
            <span className="brow-sub">{u.since ? 'Proposed ' + fmtDay(u.since) : 'In inbox.md'}</span>
          </div>
        </div>
      ))}
      <Foot>Copy /keepfold reflect and paste it into Claude to go through them.</Foot>
    </Board>
  );
}

const sum = (t: any, keys: string[]) => keys.reduce((a, k) => a + ((t || {})[k] || 0), 0);

function Knows({ pages }: { pages: any[] }) {
  const { byId } = useCtx();
  const max = Math.max(1, ...pages.filter((p) => !p.private).flatMap((p) => TIERS.map(([, k]) => sum(p.tiers, k))));
  return (
    <Board id="b-know" title="How well Keepfold knows you">
      {!pages.length && <Empty>No pages about you yet. Tell any Claude chat about yourself.</Empty>}
      {pages.map((p) => (
        <div className="krow" key={p.page}>
          <PageLink id={p.page} className="krow-ttl">{byId.get(p.page)?.title ?? p.page}</PageLink>
          {p.private ? <span className="brow-sub">A private page; not shown here.</span> : (
            <div className="kbars">
              {TIERS.map(([label, keys, say]) => {
                const v = sum(p.tiers, keys);
                return (
                  <div className="kbar" key={label}>
                    <span className="kbar-l">{label}</span>
                    <span className="kbar-t" role="img" aria-label={`${v} lines ${say}`}>{v > 0 && <span className="kbar-f" style={{ width: `${(v / max) * 100}%` }} />}</span>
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
      <Board id="b-about" title="About you" note={plural(me.length, 'page')}>
        {!me.length && <Empty>No me/ pages yet. Tell any Claude chat about yourself.</Empty>}
        {me.map((p) => (
          <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || ''} prompt={`/keepfold about ${p.id}`} brainId={p.id}
            right={(
              <IconAct label={`Show ${p.title} beside the list`} pressed={cur?.id === p.id} onClick={() => setBeside(p.id)}>
                <ChevronRight size={20} strokeWidth={1.75} aria-hidden="true" />
              </IconAct>
            )} />
        ))}
      </Board>
      <Board id="b-profile" title="Profile" note={cur?.title}>
        {cur ? (
          <div className="md me-view">{md(String(cur.body ?? ''), { resolve: (id) => byId.get(id) ?? null, onOpen: (id: string) => readerBus.open(id) })}</div>
        ) : <Empty>No profile yet. Tell any Claude chat about yourself.</Empty>}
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
      <p className="muted you-lead">{`Keepfold has ${plural(sum(know.total?.tiers, TIERS[0][1]), 'confirmed line')} about you across ${plural(pagesWith, 'page')}.`}</p>
      <div className="you-grid">
        <Waiting items={you.unconfirmed ?? []} />
        <Knows pages={know.pages as any[]} />
      </div>
      <h2 className="you-h">How your mind changed</h2>
      <MindMirror chains={you.changes ?? []} />
      <h2 className="you-h">Your pages</h2>
      <Pages />
      <h2 className="you-h">Patterns</h2>
      <Board id="b-patterns" title="Patterns Keepfold has noticed">
        {!pats.length && <Empty>No pattern notes yet. Ask a Claude chat to look for patterns in your imports.</Empty>}
        {pats.map((p) => <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || ''} brainId={p.id} />)}
      </Board>
    </div>
  );
}

export default function You() {
  const home = useHome();
  return home ? <CtxProvider home={home}><YouBody /></CtxProvider> : null;
}
