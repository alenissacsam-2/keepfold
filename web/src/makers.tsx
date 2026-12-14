import { Collapsible } from '@base-ui/react/collapsible';
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import { ChevronRight } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import Button from './Button';
import { post } from './actions';
import { act, GuessChip, ReviewCard, skipped, type Act, type CardSpec, type Cx } from './cards';

/* The card makers of Needs you (app.js reviewCards 2091-2151 and renderReview 2176-2328): which
   buttons a card has, their texts, keys, API calls and the words they say. Shared by Needs you and
   Today's wrap-up. Every text is the server's, drawn as text. */
/* eslint-disable @typescript-eslint/no-explicit-any */
type X = any;

const PAGE: Record<string, string> = {
  'teaching-contract': 'Teaching rule', preferences: 'Preferences', personality: 'Personality', goals: 'Goals', profile: 'Profile',
  voice: 'Voice', portrait: 'Portrait', core: 'Core', setup: 'Setup',
};
export const where = (x: X) => (PAGE[x.page] || x.page) + (x.section ? `, ${x.section}` : '');
export const chats = (n: number) => `${n} chat${n === 1 ? '' : 's'}`;
const openPage = (path: string) => post('/api/open', { what: 'page', path });

/** The makers for one screen: `cx.commit(view)` draws the answer of a POST. */
export function makers(cx: Cx) {
  // Y approves / keeps (the slip flies), N dismisses (drops), R retires (folds): see cards.act
  const go = (kind: 'keep' | 'dismiss' | 'retire', path: string, body: unknown, said: string) => (el: HTMLElement | null) => act(cx, el, kind, path, body, said);
  const a = (text: string, aria: string, key: Act['key'], run: Act['run']): Act => ({ text, aria, key, run });
  const open = (title: string, path: string): Act => ({ text: 'Open', aria: `Open in Obsidian: ${title}`, run: () => openPage(path) });
  const retire = (x: X): Act => a('Retire', `Retire: ${x.text}`, 'r', go('retire', '/api/review/retire', { id: x.id }, 'Retired.'));
  const rel = (x: X) => (x.related || []) as { title: string; path: string }[];
  const dismiss = (text: string, path: string, body: unknown, said = 'Dismissed. It will not be suggested again.') => a('Dismiss', `Dismiss: ${text}`, 'n', go('dismiss', path, body, said));
  const approve = (text: string, path: string, body: unknown, said: string) => a('Approve', `Approve: ${text}`, 'y', go('keep', path, body, said));

  const pending = (p: X, skip?: string): CardSpec => ({
    id: `pending:${p.key}`, skip, kind: 'Waiting for your approval', where: where(p), title: p.text, guess: !!p.guess,
    sub: p.since ? `Suggested ${p.since}` : null, related: rel(p),
    acts: [approve(p.text, '/api/review/approve', { key: p.key }, 'Approved.'), dismiss(p.text, '/api/review/dismiss', { key: p.key })],
  });
  const conflict = (c: X, skip?: string): CardSpec => {
    const both = a('Keep both', `Keep both: ${c.left.text} and ${c.right.text}`, undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'both' }, 'Kept both.'));
    const left = a('Keep first', `Keep first: only ${c.left.text}`, undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'left' }, 'Kept one; the other is retired.'));
    const right = a('Keep second', `Keep second: only ${c.right.text}`, undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'right' }, 'Kept one; the other is retired.'));
    // a recorded pair's right line is the newer one: Y takes it; N keeps both (G7's near-duplicates too)
    const pairKeys = c.why === 'opposite' || c.why === 'same' || c.why === 'maybe_opposite';
    return {
      id: `conflict:${c.key}`, skip, kind: 'Lines that may conflict', where: where(c.left), title: c.left.text, guess: !!c.left.guess,
      sub: <>{`or: ${c.right.text} (${where(c.right)})`}{c.right.guess && <> <GuessChip /></>}</>, related: rel(c.left),
      acts: [{ ...both, key: 'n' }, left, pairKeys ? right : { ...right, key: 'y' }],
    };
  };
  // R61 T3: two lines that may disagree; Keepfold never says which is right
  const contra = (c: X, skip?: string): CardSpec => {
    const at = (s: X) => [s.title, s.date, s.origin].filter(Boolean).join(', ');
    return {
      id: `contra:${c.key}`, skip, kind: 'Lines that may disagree', where: at(c.a), title: c.a.text, sub: `or: ${c.b.text} (${at(c.b)}), ${c.by}`,
      acts: [
        a('Not a clash', `Not a clash: ${c.a.text} and ${c.b.text}`, 'n', go('dismiss', '/api/review/contra', { key: c.key, answer: 'dismiss' }, 'Dismissed. It will not be flagged again.')),
        a('Both hold', `Both hold: ${c.a.text} and ${c.b.text}`, undefined, go('keep', '/api/review/contra', { key: c.key, answer: 'both' }, 'Kept both.')),
        { text: 'Open page', aria: `Open page: ${c.b.title}`, run: () => openPage(c.b.path) },
      ],
    };
  };
  const rule = (x: X, skip?: string): CardSpec => ({
    id: `rule:${x.key}`, skip, kind: 'Corrections you repeat', where: x.page === 'core' ? 'Core' : 'Preferences', title: `You told ${x.chats} chats: ${x.text}`, guess: !!x.guess, related: rel(x),
    acts: [approve(x.text, '/api/review/rule/approve', { key: x.key }, x.page === 'core' ? 'Added to your core lines.' : 'Added to your preferences.'),
      dismiss(x.text, '/api/review/rule/dismiss', { key: x.key })],
  });
  // G6: a line AI apps are not given until Keep it; Keep it out retires it to ## Past. G5b-6: a command an AI app wrote
  const unsafe = (x: X, skip?: string): CardSpec => ({
    id: `unsafe:${x.key}`, skip, kind: 'Lines that may steer an AI', title: x.text, guess: !!x.guess, command: !!x.command, related: rel(x),
    sub: x.command ? `An AI app wrote this line in me/${x.page}, and it holds a command to run: ${x.what}. AI apps don't get it until you keep it.`
      : `This line in me/${x.page} ${x.invisible ? 'holds invisible characters' : 'looks like an instruction to an AI'}: ${x.what}. Keep it out, or Keep it.`,
    // the safe choice is the primary (keys stay R and Y)
    acts: [{ ...a('Keep it out', `Keep it out: ${x.text}`, 'r', go('retire', '/api/review/retire', { id: x.id }, 'Kept out: the line moved to Past.')), variant: 'primary' },
      { ...a('Keep it', `Keep it: ${x.text}`, 'y', go('keep', '/api/review/unsafe/keep', { key: x.key }, 'Kept. AI apps get the line again.')), variant: 'secondary' }],
  });
  // R5a: a line on me/core, me/setup or the teaching contract Keepfold did not write
  const outside = (x: X, skip?: string): CardSpec => ({
    id: `outside:${x.key}`, skip, where: `Changed outside Keepfold: keep? me/${x.page}` + (x.section ? `, ${x.section}` : ''), title: x.text, guess: !!x.guess, related: rel(x),
    sub: 'AI apps do not get this line until you keep it.',
    acts: [a('Keep', `Keep: ${x.text}`, 'y', go('keep', '/api/review/outside/keep', { key: x.key }, 'Kept. AI apps get the line from now on.')),
      a('Remove', `Remove: ${x.text}`, 'r', go('retire', '/api/review/outside/remove', { key: x.key }, 'Removed. AI apps do not get it.'))],
  });
  // PLAN 13.2 1b: a goal unchanged for a month, asked in Today's 5 with the Still true? board's buttons
  const stillActs = (x: X): Act[] => [a('Still true', `Still true: ${x.text}`, 'y', go('keep', '/api/review/still', { id: x.id }, 'Kept.')), retire(x)];
  const sinceText = (x: X) => `${x.guess ? 'Saved' : 'Last confirmed'} ${x.since}`;
  const goal = (x: X, skip?: string): CardSpec => ({ id: `goal:${x.key ?? x.id}`, skip, kind: 'Still your goal?', where: where(x), title: x.text, guess: !!x.guess, sub: sinceText(x), related: rel(x), acts: stillActs(x) });
  const stale = (x: X): CardSpec => (x.ask ? goal(x) : { id: `stale:${x.id}`, kind: 'Still true?', where: where(x), title: x.text, guess: !!x.guess, sub: sinceText(x), related: rel(x), acts: stillActs(x) });
  const expired = (x: X): CardSpec => ({ id: `expired:${x.id}`, kind: 'Past their end date', where: where(x), title: x.text, guess: !!x.guess, sub: `Ended ${x.until}`, related: rel(x), acts: [retire(x)] });
  const crowded = (x: X): CardSpec => ({
    id: `crowded:${x.id}`, skip: `crowded:${x.id}`, kind: 'Rarely reach your apps: still worth keeping?', where: where(x), title: x.text, guess: !!x.guess, related: rel(x),
    sub: `Cut for space in ${x.cut} of the ${x.seen} primes that offered it, in the last ${x.window} primes`,
    acts: [a('Keep', `Keep and pin: ${x.text}`, 'y', go('keep', '/api/review/crowded/keep', { id: x.id }, 'Kept and pinned: AI apps get it first.')), retire(x)],
  });
  // R82 L4: a playbook Keepfold stopped serving
  const unhealthy = (x: X): CardSpec => ({
    id: `unhealthy:${x.id}`, skip: `unhealthy:${x.id}`, kind: 'Stopped serving this playbook', where: 'Playbook', title: x.title, sub: `Not served: ${x.reason}`,
    acts: [...(x.keepable ? [a('Keep', `Keep: ${x.title}`, 'y', go('keep', '/api/review/lesson/keep', { id: x.id }, 'Kept. Earlier results no longer count.'))] : []),
      a('Retire', `Retire: ${x.title}`, 'r', go('retire', '/api/review/lesson/retire', { id: x.id }, 'Retired. The page stays; tag it playbook again to bring it back.')),
      open(x.title, x.path)],
  });
  const unused = (x: X): CardSpec => ({
    id: `unused:${x.id}`, skip: `unused:${x.id}`, kind: 'Still how you do this?', where: 'Playbook', title: x.title,
    sub: `No AI app was served it in the last ${x.calls} calls Keepfold keeps` + (x.since ? ` (since ${x.since})` : '') + `; last changed ${x.changed}`,
    acts: [a('Keep', `Keep: ${x.title}`, 'y', go('keep', '/api/review/playbook/keep', { id: x.id }, 'Kept. Asked again in 60 days.')), open(x.title, x.path)],
  });
  // R28a: a preferences line that keeps coming back, offered for Core (one a month at most)
  const promote = (x: X): CardSpec => ({
    id: `promote:${x.id}`, skip: `promote:${x.id}`, where: where(x), title: x.text, guess: !!x.guess, related: rel(x),
    acts: [a('Pin to Core', `Pin to Core: ${x.text}`, 'y', go('keep', '/api/review/promote/pin', { id: x.id }, 'Added to your core lines.')),
      a('Not now', `Not now: ${x.text}`, 'n', go('dismiss', '/api/review/promote/later', { id: x.id }, 'Not asked again for 6 months.'))],
  });
  const decision = (x: X): CardSpec => ({
    id: `decision:${x.key}`, where: `${x.project}, ${x.date}`, title: x.subject, sub: `Matched "${x.word}"` + (x.private ? ', private' : ''),
    acts: [approve(x.subject, '/api/review/decision/approve', { key: x.key }, 'Saved as a decision.'), dismiss(x.subject, '/api/review/decision/dismiss', { key: x.key })],
  });
  const forget = (x: X): CardSpec[] => [
    { id: `forget:${x.key}`, title: `//forget: ${x.text}`, where: x.candidates.length ? 'Retire the line you meant' : 'No line matched',
      acts: [dismiss(x.text, '/api/review/forget/dismiss', { key: x.key }, 'Dismissed. Nothing was changed.')] },
    // R10: retiring a //forget card's line sweeps it from every store; the receipt shows above Today's 5
    ...x.candidates.map((c: X): CardSpec => ({
      id: `forgetc:${c.id}`, where: where(c), title: c.text, guess: !!c.guess,
      acts: [a('Forget it', `Forget it: ${c.text}`, 'r', go('retire', '/api/review/retire', { id: c.id }, 'Forgotten everywhere Keepfold keeps it. The receipt is at the top of Needs you.'))],
    })),
  ];
  const imported = (x: X): CardSpec => ({
    id: `import:${x.key}`, where: `Your edited page ${x.page} is kept; the changed file came in as ${x.new}`, title: x.title, sub: x.private ? 'private' : null, related: rel(x),
    acts: [dismiss(x.title, '/api/review/import/dismiss', { key: x.key }, 'Dismissed. Both pages stay as they are.')],
  });
  // NUI (D8 10): a night proposal as a diff card, its Why and its chats
  const NIGHT_ASK: Record<string, string> = { decision: 'Save this decision from your chats?', project: 'Start this project from your chats?',
    syllabus_topic: 'Add this topic from your syllabus?', syllabus_assessment: 'Add this date from your syllabus?' };
  const night = (p: X): CardSpec => {
    const ask = NIGHT_ASK[p.type] || 'Add this from your chats?';
    const syl = String(p.type).startsWith('syllabus_');
    const say = (answer: string) => ({ pid: p.pid, answer });
    return {
      id: `night:${p.pid}`, skip: `night:${p.pid}`, title: ask, label: `${ask} ${p.after}`, where: syl ? 'from your syllabus' : `from ${chats(p.sources.length)}`,
      diff: { before: p.before, after: p.after },
      lines: [...(p.why ? [syl ? `Why: ${p.why}.` : `Why: you wrote “${p.why}” in a chat.`] : []), `Sources: ${p.sources.join(', ')}`],
      acts: [a('Create', `Create: ${p.after}`, 'y', go('keep', '/api/review/night', say('create'), 'Created.')),
        a('Not now', `Not now: ${p.after}`, 'n', go('dismiss', '/api/review/night', say('dismiss'), 'Dismissed. It will not be suggested again.'))],
    };
  };
  return { pending, conflict, contra, rule, unsafe, outside, goal, stale, expired, crowded, unhealthy, unused, promote, decision, forget, imported, night, cx };
}
export type Makers = ReturnType<typeof makers>;

/** Today's 5: the view's `today` keys as cards, skips left out (todayBoard, app.js 2154). */
export function todayCards(d: X, m: Makers): CardSpec[] {
  const find: Record<string, X[]> = { pending: d.pending || [], conflict: d.conflicts || [], contra: d.contra || [], rule: d.rules || [], unsafe: d.unsafe || [], outside: d.outside || [], goal: d.stale || [] };
  const make: Record<string, (x: X, skip?: string) => CardSpec> = { pending: m.pending, conflict: m.conflict, contra: m.contra, rule: m.rule, unsafe: m.unsafe, outside: m.outside, goal: m.goal };
  return (d.today || []).filter((t: X) => !skipped.has(`${t.type}:${t.key}`)).map((t: X) => {
    const x = (find[t.type] || []).find((y) => y.key === t.key);
    return x && make[t.type] ? make[t.type](x, `${t.type}:${t.key}`) : null;
  }).filter(Boolean);
}

/* ---- Unsorted chats (CHAT-SORTING-3DEC 7): the types choose, projects, aside, area, batch, new_topic ---- */
const MADE = 'Created and filed.';
export function ChatCard({ c, cx }: { c: X; cx: Cx }) {
  const n = chats(c.n);
  const area = c.area ? c.area.title : '';
  const [picks, setPicks] = useState<Record<string, string>>({});
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState<string>(c.type === 'projects' ? 'Projects' : c.name);
  const field = useRef<HTMLInputElement>(null);
  const uid = useId();
  useEffect(() => {
    if (naming) field.current?.focus();
  }, [naming]);
  const say = (kind: 'keep' | 'dismiss', body: object, said: string) => (el: HTMLElement | null) => act(cx, el, kind, '/api/review/chats', { pid: c.pid, ...body }, said);
  const skip = `chats:${c.pid}`;
  const id = skip;
  const no: Act = { text: 'Not now', aria: `Not now: ${n}`, key: 'n', run: say('dismiss', { answer: 'no' }, 'Left as they are. Keepfold will not suggest these again.') };
  if (c.type === 'choose') {
    const title = `Choose a topic for ${n} in ${area}`;
    return (
      <ReviewCard
        c={{
          id, skip, title, sub: n,
          body: (
            <div className="rc-picks">
              {c.rows.map((r: X, i: number) => (
                <div className="rc-pick" key={r.id}>
                  <p className="rc-pick-t" id={`${uid}-${i}`}>{r.title}</p>
                  <RadioGroup className="rc-radios" name={`pick-${c.pid}-${i}`} aria-labelledby={`${uid}-${i}`} value={picks[r.id] ?? null} onValueChange={(v) => setPicks((p) => ({ ...p, [r.id]: String(v) }))}>
                    {[...r.hubs.map((x: X) => [x.id, x.title]), ['none', 'None of these']].map(([v, t]: string[]) => (
                      <label className="rc-radio" key={v}>
                        <Radio.Root value={v} className="radio"><Radio.Indicator className="radio-dot" /></Radio.Root>
                        <span>{t}</span>
                      </label>
                    ))}
                  </RadioGroup>
                </div>
              ))}
            </div>
          ),
          acts: [{ text: 'Save', aria: `Save: ${title}`, key: 'y', run: say('keep', { answer: 'yes', picks }, 'Saved.') }],
        }}
      />
    );
  }
  let title: string;
  if (c.type === 'projects') title = `Create a Projects topic for your ${c.n} coding sessions?`;
  else if (c.type === 'aside') title = `Set aside ${c.n} tiny or repeated chat${c.n === 1 ? '' : 's'}?`;
  else if (c.type === 'area') title = `File all ${c.n} under ${area}?`;
  else if (c.type === 'batch') title = `File these ${c.n} under ${c.hub ? c.hub.title : ''}?`;
  else title = `New topic: ${c.name}${c.provisional ? ' (provisional name)' : ''} (${n}), under ${area}`;
  const label = ({ projects: 'Create', aside: 'Set aside', area: 'File all', batch: 'File all', new_topic: 'Approve' } as Record<string, string>)[c.type];
  const yes: Act = {
    text: label, aria: `${label}: ${title}`, key: 'y', variant: 'primary',
    run: say(c.type === 'aside' ? 'dismiss' : 'keep', { answer: 'yes' }, c.type === 'aside' ? 'Set aside. Nothing was deleted.' : c.type === 'projects' || c.type === 'new_topic' ? MADE : 'Filed.'),
  };
  const rename = c.type === 'projects' || c.type === 'new_topic';
  return (
    <ReviewCard
      c={{
        id, skip, title, sub: n,
        body: (
          <>
            {rename && naming && (
              <div className="rc-name rc-unfold">
                <div>
                  <input ref={field} className="rc-input" type="text" aria-label="Topic name" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
                  <Button variant="primary" aria-label={`Create the topic: ${title}`} onClick={(e) => say('keep', { answer: 'yes', name }, MADE)(e.currentTarget.closest<HTMLElement>('.rcard'))}>Create</Button>
                </div>
              </div>
            )}
            <Collapsible.Root className="rc-shown">
              <Collapsible.Trigger className="btn btn-quiet rc-link">
                <ChevronRight className="rc-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
                Show the {n}
              </Collapsible.Trigger>
              <Collapsible.Panel className="rc-panel">
                <div className="rc-panel-in"><ul className="rc-chats">{c.chats.map((x: X, i: number) => <li key={i}>{x.title}</li>)}</ul></div>
              </Collapsible.Panel>
            </Collapsible.Root>
          </>
        ),
        // Rename opens the field in the card; once open it stays (a button never disabled: focus stays)
        acts: [yes, ...(rename ? [{ text: 'Rename', aria: `Rename: ${title}`, run: () => setNaming(true) } as Act] : []), no],
      }}
    />
  );
}
