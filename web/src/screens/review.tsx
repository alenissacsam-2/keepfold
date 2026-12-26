import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Btn, Seg, Tile } from '../kit';
import Mascot from '../Mascot';
import { receiptsTick, setReview } from '../actions';
import { answered, bump, enqueue, open, type CardSpec, type Cx } from '../cards';
import { putSection } from '../lifecycle';
import { ChatCard, chatTitle, makers, todayCards } from '../makers';
import { t, tn, tr } from '../i18n';
import { useStore } from '../store';
import { waitingCount } from '../dash/home/needsQueue';
import { show } from '../route';
import type { Screen } from '../screens';
import { item, QueueView, type QItem } from './queue';
import { chipped, VocabLegend, vocabOf } from './vocab';
import './queue.css';

/** The Forgotten receipt: the server's lines as text; a leading "- " becomes a list item and the "Forgotten:" the heading already says is dropped. */
function Receipt({ lines }: { lines: string[] }) {
  const out: ReactNode[] = [];
  let items: string[] = [];
  const flush = () => { if (items.length) out.push(<ul key={`u${out.length}`} className="rc-receipt-list">{items.map((t, i) => <li key={i}>{t}</li>)}</ul>); items = []; };
  lines.forEach((raw) => {
    const t = raw.trim();
    if (/^[-*]\s+/.test(t)) { items.push(t.replace(/^[-*]\s+/, '')); return; }
    flush();
    const p = t.replace(/^Forgotten:\s*/i, '');
    if (p) out.push(<p key={`p${out.length}`} className="rc-receipt">{p}</p>);
  });
  flush();
  return <div className="rc-receipt-body">{out}</div>;
}

/** Nothing waits: the sleeping box, one sentence, one way on. */
export const Clear = () => (
  <Tile as="section" className="rq-clear" aria-labelledby="rq-clear-h">
    <Mascot state="sleep" size={64} />
    <div>
      <h2 id="rq-clear-h" className="t-title">{t('Done for today')}</h2>
      <p>{t('Nothing else needs you. Keepfold saves and tidies the rest itself.')}</p>
      <Btn variant="ghost" data-flush onClick={() => show('tonight', true)}>{t('Open today’s wrap-up')}</Btn>
    </div>
  </Tile>
);

/** The chat cards "File all suggested" answers: the server's night.cards.BATCH (a topic that already exists). */
const BATCHED = ['area', 'batch'];

/** The Tidy chats header: what the batch does and its button (one session on the server, so one Undo takes it all back). */
function FileAll({ n, ids, cx }: { n: number; ids: string[]; cx: Cx }) {
  // the cards go at once; the server files them in the queue, and the receipt's toast carries Undo
  const run = () => enqueue({ cx, ids, path: '/api/review/chats/file-all', body: {}, after: () => void receiptsTick() }, true);
  return (
    <div className="rq-batch">
      <p className="t-raw">{t('Files every suggestion that goes under a topic you already have. A suggestion that needs a name or a choice stays here for you.')}</p>
      <Btn variant="primary" sm data-sound="keep" onClick={run}>{tn(n, 'File all suggested ({n} chat)', 'File all suggested ({n} chats)')}</Btn>
    </div>
  );
}

/* Needs you: the whole line of questions, Today's 5 first, then every other board in its old order. One card at a time, the rest in a list
   beside it. The server's view is the one source: a POST answers with the new view, which replaces the cached answer. */
/* eslint-disable @typescript-eslint/no-explicit-any */
function Needs({ d }: { d: any }) {
  useStore(bump); // an answered card leaves the lists at once
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('review', r) }), []);
  const m = makers(cx);
  // a card Today's 5 shows is not asked again further down
  const above = new Set<string>((d.today || []).map((x: any) => `${x.type}:${x.key}`));
  const rest = (type: string, rows?: any[]) => (rows || []).filter((x) => !above.has(`${type}:${x.key}`));
  const pairs = rest('conflict', d.conflicts), rules = rest('rule', d.rules), stale = rest('goal', d.stale);
  const allRules = rules.length > 1 ? (
    <Btn sm aria-label={t('Approve all {n} repeated corrections', { n: rules.length })} data-sound="keep"
      onClick={() => enqueue({ cx, ids: rules.map((x) => `rule:${x.key}`), path: '/api/review/rule/approve-all', body: { keys: rules.map((x) => x.key) }, said: 'Added to your lines.', hold: true }, true)}>
      {t('Approve all')}
    </Btn>
  ) : undefined;
  const specs: CardSpec[] = [
    ...todayCards(d, m).map(chipped),
    ...(d.night || []).map(m.night),
    ...(d.interview || []).map(m.interview),
    ...rest('pending', d.pending).map((p) => chipped(m.pending(p))),
    ...(d.expired || []).map((x: any) => chipped(m.expired(x))),
    ...stale.map((x) => chipped(m.stale(x))),
    ...(d.crowded || []).map(m.crowded),
    ...(d.unhealthy || []).map(m.unhealthy),
    ...(d.unused || []).map(m.unused),
    ...(d.promote || []).map(m.promote),
  ];
  const later: CardSpec[] = [
    ...pairs.map((c) => m.conflict(c)),
    ...rest('contra', d.contra).map((c) => m.contra(c)),
    ...rules.map((x) => ({ ...m.rule(x), body: allRules })),
    ...(d.decisions || []).map(m.decision),
    ...(d.forget || []).flatMap(m.forget),
    ...(d.forgetting || []).map(m.forgetting),
    ...(d.retire_asks || []).map(m.retireAsk),
    ...(d.forget_asks || []).map(m.forgetAsk),
    ...(d.imports || []).map(m.imported),
    ...(d.sync_copies || []).map(m.syncCopies),
    ...rest('unsafe', d.unsafe).map((x) => m.unsafe(x)),
    ...(d.unsafe || []).flatMap((x: any) => (x.siblings || []).map((s: any) => m.sibling(x, s))),
    ...rest('outside', d.outside).map((x) => m.outside(x)),
  ];
  // two queues over one API: what is about you (the badge and the box count these), and the chat-filing suggestions
  const chats: QItem[] = open((d.chats || []).map((c: any) => ({ id: `chats:${c.pid}`, kind: t('Unsorted chats'), title: chatTitle(c), later: `chats:${c.pid}`, keys: c.type === 'choose' ? ['y'] : ['y', 'n'], node: <ChatCard c={c} cx={cx} /> })));
  const about = open([...specs.map(item), ...later.map(item)]);
  // the one count: Today's 5 not yet answered, the sidebar badge's and Home's too (waitingCount); every other open card is "can wait"
  const waiting = waitingCount(d, about.length, answered);
  useEffect(() => setReview(waiting), [waiting]);
  const batched = (d.chats || []).filter((c: any) => BATCHED.includes(c.type) && !answered.has(`chats:${c.pid}`));
  const batch = batched.reduce((k: number, c: any) => k + c.n, 0);
  const [pick, setPick] = useState<'about' | 'tidy'>('about');
  const tab = !chats.length ? 'about' : !about.length ? 'tidy' : pick;
  const items = tab === 'tidy' ? chats : about;
  const lines: string[] = d.receipt_lines || [];
  const chips = [...specs, ...later].some((c) => vocabOf(c));
  return (
    <div>
      {about.length > 0 && <p className="rq-lead t-raw">{waiting > 0 && (waiting === 1 ? tr('{n} needs you.', { n: <b>{waiting}</b> }) : tr('{n} need you.', { n: <b>{waiting}</b> }))}{about.length > waiting && ` ${t('{n} can wait.', { n: about.length - waiting })}`}{Number(d.guesses) > 0 && ` ${tn(Number(d.guesses), '{n} is a guess', '{n} are guesses')}.`}</p>}
      {lines.length > 0 && (
        <Tile as="section" id="forget-receipt" className="rq-receipt" aria-labelledby="forget-receipt-h">
          <h2 id="forget-receipt-h" className="t-label">{t('Forgotten')}</h2>
          <Receipt lines={lines} />
        </Tile>
      )}
      {chats.length > 0 && (
        <div className="rq-tabs">
          <Seg label={t('Which queue')} value={tab} onChange={(v) => setPick(v as 'about' | 'tidy')}
            items={[{ id: 'about', label: t('About you ({n})', { n: about.length }) }, { id: 'tidy', label: t('Tidy chats ({n})', { n: chats.length }) }]} />
        </div>
      )}
      {tab === 'tidy' && batch > 0 && <FileAll n={batch} ids={batched.map((c: any) => `chats:${c.pid}`)} cx={cx} />}
      <QueueView key={tab} items={items} waiting={tab === 'about' ? waiting : undefined} heading={tab === 'tidy' ? t('Tidy chats') : t('Needs you')} empty={<Clear />} />
      {chips && tab === 'about' && items.length > 0 && <VocabLegend />}
    </div>
  );
}

export const screen: Screen = (d) => <Needs d={d} />;
