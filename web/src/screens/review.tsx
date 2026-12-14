import { useEffect, useMemo, useRef, type ReactNode } from 'react';
import { Card } from './card';
import Button from '../Button';
import { setReview } from '../actions';
import { act, Group, MoreFold, ReviewCard, skipped, TodayBoard, useCardRoot } from '../cards';
import { putSection } from '../lifecycle';
import { ChatCard, makers, todayCards } from '../makers';
import { t, tr } from '../i18n';
import { show } from '../route';
import type { Screen } from '../screens';
import { chipped, Lead, VocabLegend, vocabOf } from './r3a';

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

/* R4 Needs you (app.js renderReview 2176-2328): the Forgotten receipt, Today's 5 or Done for today,
   and every other board folded under "More, only if you want (N)". The server's view is the one
   source: a POST answers with the new view, which replaces the cached answer. */
/* eslint-disable @typescript-eslint/no-explicit-any */
function Needs({ d }: { d: any }) {
  const root = useRef<HTMLDivElement>(null);
  useCardRoot(root);
  useEffect(() => setReview(d.count), [d.count]);
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('review', r) }), []);
  const m = makers(cx);
  // D4: every board but Today's 5 sits folded; the fold leaves out the cards Today's 5 shows above and counts only what it holds
  const above = new Set<string>((d.today || []).map((t: any) => `${t.type}:${t.key}`).filter((k: string) => !skipped.has(k)));
  const rest = (type: string, rows?: any[]) => (rows || []).filter((x) => !above.has(`${type}:${x.key}`));
  const pending = rest('pending', d.pending), pairs = rest('conflict', d.conflicts), flags = rest('contra', d.contra), rules = rest('rule', d.rules),
    unsafe = rest('unsafe', d.unsafe), outside = rest('outside', d.outside), stale = rest('goal', d.stale);
  const folded = (d.more || 0) - ([[d.pending, pending], [d.conflicts, pairs], [d.contra, flags], [d.rules, rules], [d.unsafe, unsafe], [d.outside, outside], [d.stale, stale]] as [any[], any[]][])
    .reduce((n, [all, left]) => n + (all || []).length - left.length, 0);
  const live = (list: any[] | undefined, prefix: string, id = 'id') => (list || []).filter((x) => !skipped.has(`${prefix}:${x[id]}`));
  const crowded = live(d.crowded, 'crowded'), unhealthy = live(d.unhealthy, 'unhealthy'), unused = live(d.unused, 'unused'), promote = live(d.promote, 'promote');
  const n = (l?: any[]) => String((l || []).length);
  const lines: string[] = d.receipt_lines || [];
  const allRules = rules.length > 1 ? (
    <Button aria-label={t('Approve all {n} repeated corrections', { n: rules.length })}
      onClick={(e) => act(cx, e.currentTarget.closest<HTMLElement>('.rcard'), 'keep', '/api/review/rule/approve-all', { keys: rules.map((x) => x.key) }, 'Added to your lines.')}>
      {t('Approve all')}
    </Button>
  ) : undefined;
  const today = todayCards(d, m).map(chipped);
  // the legend stays on the page while any chip is: one Today's 5 shows, or a card the fold holds
  const chips = today.some((c) => vocabOf(c)) || (d.expired || []).length + stale.length > 0 || pending.some((p) => vocabOf(m.pending(p)));
  return (
    <div ref={root}>
      {d.count > 0 && <Lead>{d.count === 1 ? tr('{n} needs you. Clear it and the box sleeps.', { n: <b>{d.count}</b> }) : tr('{n} need you. Clear them and the box sleeps.', { n: <b>{d.count}</b> })}</Lead>}
      {chips && <VocabLegend />}
      {lines.length > 0 && (
        <Card title={t('Forgotten')} note="receipt" id="forget-receipt">
          <Receipt lines={lines} />
        </Card>
      )}
      <TodayBoard cards={today} guesses={Number(d.guesses) || 0} extra={today.length === 0 ? (
        <div className="rc-extra"><Button variant="quiet" onClick={() => show('tonight', true)}>{t('Open today’s wrap-up')}</Button></div>
      ) : undefined} />
      <MoreFold n={folded}>
        <Group title={t('From your chats')} note={n(d.night)} empty={t('Nothing from your chats yet. Decisions and projects the Night shift finds in your chats wait here the morning after.')}>
          {(d.night || []).map((p: any) => <ReviewCard key={p.pid} c={m.night(p)} />)}
        </Group>
        <Group title={t('Waiting for your approval')} note={String(pending.length)} empty={t('Nothing is waiting.')}>
          {pending.map((p) => <ReviewCard key={p.key} c={chipped(m.pending(p))} />)}
        </Group>
        <Group title={t('Past their end date')} note={n(d.expired)} empty={t('No line is past its end date.')}>
          {(d.expired || []).map((x: any) => <ReviewCard key={x.id} c={chipped(m.expired(x))} />)}
        </Group>
        <Group title={t('Still true?')} note={String(stale.length)} empty={t('Nothing to check this month.')}>
          {stale.map((x) => <ReviewCard key={x.id} c={chipped(m.stale(x))} />)}
        </Group>
        <Group title={t('Rarely reach your apps: still worth keeping?')} note={String(crowded.length)} empty={t('No line is crowded out.')}>
          {crowded.map((x) => <ReviewCard key={x.id} c={m.crowded(x)} />)}
        </Group>
        <Group title={t('Stopped serving this playbook')} note={String(unhealthy.length)} empty={t('Every playbook is still served.')}>
          {unhealthy.map((x) => <ReviewCard key={x.id} c={m.unhealthy(x)} />)}
        </Group>
        <Group title={t('Still how you do this?')} note={String(unused.length)} empty={t('Every playbook reached an AI app lately.')}>
          {unused.map((x) => <ReviewCard key={x.id} c={m.unused(x)} />)}
        </Group>
        {promote.map((x) => (
          <Group key={x.id} title={t('You keep coming back to this. Pin it to Core?')} note="1">
            <ReviewCard c={m.promote(x)} />
          </Group>
        ))}
        <Group title={t('Unsorted chats')} note={n(d.chats)} empty={t('No chats wait for a topic.')}>
          {(d.chats || []).map((c: any) => <ChatCard key={c.pid} c={c} cx={cx} />)}
        </Group>
        <Group title={t('Lines that may conflict')} note={String(pairs.length)} empty={t('No lines seem to conflict.')}>
          {pairs.map((c) => <ReviewCard key={c.key} c={m.conflict(c)} />)}
        </Group>
        <Group title={t('Lines that may disagree')} note={String(flags.length)} empty={t('No lines seem to disagree.')}>
          {flags.map((c) => <ReviewCard key={c.key} c={m.contra(c)} />)}
        </Group>
        <Group title={t('Corrections you repeat')} note={String(rules.length)} action={allRules} empty={t('No repeated corrections found.')}>
          {rules.map((x) => <ReviewCard key={x.key} c={m.rule(x)} />)}
        </Group>
        <Group title={t('Decisions in your commits')} note={n(d.decisions)} empty={t('No decisions found in your commits.')}>
          {(d.decisions || []).map((x: any) => <ReviewCard key={x.key} c={m.decision(x)} />)}
        </Group>
        <Group title={t('Lines you asked to forget')} note={n(d.forget)} empty={t('Nothing to forget.')}>
          {(d.forget || []).flatMap((x: any) => m.forget(x)).map((c: any) => <ReviewCard key={c.id} c={c} />)}
        </Group>
        <Group title={t('Imported notes you edited')} note={n(d.imports)} empty={t('No edited imports.')}>
          {(d.imports || []).map((x: any) => <ReviewCard key={x.key} c={m.imported(x)} />)}
        </Group>
        <Group title={t('Lines that may steer an AI')} note={String(unsafe.length)} empty={t('No line looks like an instruction to an AI.')}>
          {unsafe.map((x) => <ReviewCard key={x.key} c={m.unsafe(x)} />)}
        </Group>
        <Group title={t('Changed outside Keepfold')} note={String(outside.length)} empty={t('No line changed outside Keepfold.')}>
          {outside.map((x) => <ReviewCard key={x.key} c={m.outside(x)} />)}
        </Group>
      </MoreFold>
    </div>
  );
}

export const screen: Screen = (d) => <Needs d={d} />;
