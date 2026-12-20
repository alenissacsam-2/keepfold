import { useEffect, useMemo, type ReactNode } from 'react';
import { Btn, Tile } from '../kit';
import Mascot from '../Mascot';
import { setReview } from '../actions';
import { act, type CardSpec } from '../cards';
import { putSection } from '../lifecycle';
import { ChatCard, chatTitle, makers, todayCards } from '../makers';
import { t, tn, tr } from '../i18n';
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
      <Btn variant="primary" onClick={() => show('tonight', true)}>{t('Open today’s wrap-up')}</Btn>
    </div>
  </Tile>
);

/* Needs you: the whole line of questions, Today's 5 first, then every other board in its old order. One card at a time, the rest in a list
   beside it. The server's view is the one source: a POST answers with the new view, which replaces the cached answer. */
/* eslint-disable @typescript-eslint/no-explicit-any */
function Needs({ d }: { d: any }) {
  useEffect(() => setReview(d.count), [d.count]);
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('review', r) }), []);
  const m = makers(cx);
  // a card Today's 5 shows is not asked again further down
  const above = new Set<string>((d.today || []).map((x: any) => `${x.type}:${x.key}`));
  const rest = (type: string, rows?: any[]) => (rows || []).filter((x) => !above.has(`${type}:${x.key}`));
  const pairs = rest('conflict', d.conflicts), rules = rest('rule', d.rules), stale = rest('goal', d.stale);
  const allRules = rules.length > 1 ? (
    <Btn sm aria-label={t('Approve all {n} repeated corrections', { n: rules.length })} data-sound="keep"
      onClick={(e) => act(cx, e.currentTarget.closest<HTMLElement>('.rcard'), 'keep', '/api/review/rule/approve-all', { keys: rules.map((x) => x.key) }, 'Added to your lines.')}>
      {t('Approve all')}
    </Btn>
  ) : undefined;
  const specs: CardSpec[] = [
    ...todayCards(d, m).map(chipped),
    ...(d.night || []).map(m.night),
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
    ...(d.imports || []).map(m.imported),
    ...rest('unsafe', d.unsafe).map((x) => m.unsafe(x)),
    ...rest('outside', d.outside).map((x) => m.outside(x)),
  ];
  const chats: QItem[] = (d.chats || []).map((c: any) => ({ id: `chats:${c.pid}`, kind: t('Unsorted chats'), title: chatTitle(c), later: `chats:${c.pid}`, node: <ChatCard c={c} cx={cx} /> }));
  const items = [...specs.map(item), ...chats, ...later.map(item)];
  const lines: string[] = d.receipt_lines || [];
  const chips = [...specs, ...later].some((c) => vocabOf(c));
  return (
    <div>
      {d.count > 0 && <p className="rq-lead t-raw">{d.count === 1 ? tr('{n} needs you. Clear it and the box sleeps.', { n: <b>{d.count}</b> }) : tr('{n} need you. Clear them and the box sleeps.', { n: <b>{d.count}</b> })}{Number(d.guesses) > 0 && ` ${tn(Number(d.guesses), '{n} is a guess', '{n} are guesses')}.`}</p>}
      {lines.length > 0 && (
        <Tile as="section" id="forget-receipt" className="rq-receipt" aria-labelledby="forget-receipt-h">
          <h2 id="forget-receipt-h" className="t-label">{t('Forgotten')}</h2>
          <Receipt lines={lines} />
        </Tile>
      )}
      <QueueView items={items} heading={t('Needs you')} empty={<Clear />} />
      {chips && items.length > 0 && <VocabLegend />}
    </div>
  );
}

export const screen: Screen = (d) => <Needs d={d} />;
