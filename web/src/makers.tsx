import { RadioGroup } from '@base-ui/react/radio-group';
import { useEffect, useId, useRef, useState } from 'react';
import { Btn, ChoiceCard } from './kit';
import { post } from './actions';
import { t, tn } from './i18n';
import { act, Fold, GuessChip, ReviewCard, type Act, type CardSpec, type Cx } from './cards';
import { shownTitle } from './titleText';

/* The card makers of Needs you (app.js reviewCards 2091-2151 and renderReview 2176-2328): which
   buttons a card has, their texts, keys, API calls and the words they say. Shared by Needs you and
   Today's wrap-up. Every text is the server's, drawn as text. */
/* eslint-disable @typescript-eslint/no-explicit-any */
type X = any;

const PAGE: Record<string, string> = {
  'teaching-contract': t('Teaching rule'), preferences: t('Preferences'), personality: t('Personality'), goals: t('Goals'), profile: t('Profile'),
  voice: t('Voice'), portrait: t('Portrait'), core: t('Core'), setup: t('Setup'),
};
export const where = (x: X) => (PAGE[x.page] || x.page) + (x.section ? `, ${x.section}` : '');
const BOTH_MANY = t('Kept both for {n} pairs.');
export const chats = (n: number) => tn(n, '{n} chat', '{n} chats');
const openPage = (path: string) => post('/api/open', { what: 'page', path });

/** The small makers every card shares: an action's button, and the Yes/No pair of a line about the learner. `cx.commit(view)` draws the answer of a POST. */
function helpers(cx: Cx) {
  // Y approves / keeps (the slip flies), N dismisses (drops), R retires (folds): see cards.act
  // many: the words when two or more such answers finish together ({n})
  const go = (kind: 'keep' | 'dismiss' | 'retire', path: string, body: unknown, said: string, many?: string, hold?: boolean) => (el: HTMLElement | null) => act(cx, el, kind, path, body, said, many, hold);
  const a = (text: string, aria: string, key: Act['key'], run: Act['run']): Act => ({ text, aria, key, run });
  const open = (title: string, path: string): Act => ({ text: t('Open'), aria: t('Open in Obsidian: {text}', { text: title }), run: () => openPage(path) });
  const retire = (x: X): Act => a(t('Retire'), t('Retire: {text}', { text: x.text }), 'r', go('retire', '/api/review/retire', { id: x.id }, t('Retired.')));
  const rel = (x: X) => (x.related || []) as { title: string; path: string }[];
  // a line about the learner is answered "Yes, right" or "Not right" (the primary and the ghost); the other cards keep their own words
  const dismiss = (text: string, path: string, body: unknown, said = t('Dismissed. It will not be suggested again.'), about = false): Act => about
    ? { ...a(t('Not right'), t('Not right: {text}', { text }), 'n', go('dismiss', path, body, said)), variant: 'ghost' }
    : a(t('Dismiss'), t('Dismiss: {text}', { text: text }), 'n', go('dismiss', path, body, said));
  const approve = (text: string, path: string, body: unknown, said: string, about = false) => about
    ? a(t('Yes, right'), t('Yes, right: {text}', { text }), 'y', go('keep', path, body, said))
    : a(t('Approve'), t('Approve: {text}', { text: text }), 'y', go('keep', path, body, said));

  return { go, a, open, retire, rel, dismiss, approve };
}
type Helpers = ReturnType<typeof helpers>;

/** Cards about a line: waiting for a yes, clashes, repeated corrections, lines that may steer an AI, and lines changed outside Keepfold. */
function lineCards(h: Helpers) {
  const { go, a, open, retire, rel, dismiss, approve } = h;
  const pending = (p: X, skip?: string): CardSpec => ({
    id: `pending:${p.key}`, skip, kind: t('Waiting for your approval'), where: where(p), title: p.text, guess: !!p.guess,
    sub: p.since ? t('Suggested {since}', { since: p.since }) : null, since: p.since, related: rel(p),
    why: t('A line about you is waiting for your say-so.'), change: t('Yes adds it to your page, and AI apps start getting it. Not right keeps it out for good.'),
    acts: [approve(p.text, '/api/review/approve', { key: p.key }, t('Approved.'), true), dismiss(p.text, '/api/review/dismiss', { key: p.key }, undefined, true)],
  });
  const conflict = (c: X, skip?: string): CardSpec => {
    const both = a(t('Keep both'), t('Keep both: {a} and {b}', { a: c.left.text, b: c.right.text }), undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'both' }, t('Kept both.'), BOTH_MANY));
    const left = a(t('Keep first'), t('Keep first: only {text}', { text: c.left.text }), undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'left' }, t('Kept one; the other is retired.')));
    const right = a(t('Keep second'), t('Keep second: only {text}', { text: c.right.text }), undefined, go('keep', '/api/review/conflict', { key: c.key, keep: 'right' }, t('Kept one; the other is retired.')));
    // a recorded pair's right line is the newer one: Y takes it; N keeps both (G7's near-duplicates too)
    const pairKeys = c.why === 'opposite' || c.why === 'same' || c.why === 'maybe_opposite';
    return {
      id: `conflict:${c.key}`, skip, kind: t('Lines that may conflict'), where: where(c.left), title: c.left.text, guess: !!c.left.guess,
      sub: <>{t('or: {line} ({where})', { line: c.right.text, where: where(c.right) })}{c.right.guess && <> <GuessChip /></>}</>, related: rel(c.left),
      why: t('Two lines on your pages say different things.'), change: t('Keeping one retires the other. Keep both changes nothing.'),
      acts: [{ ...both, key: 'n' }, left, pairKeys ? right : { ...right, key: 'y' }],
    };
  };
  // R61 T3: two lines that may disagree; Keepfold never says which is right
  const contra = (c: X, skip?: string): CardSpec => {
    const at = (s: X) => [s.title && shownTitle(s.title), s.date, s.origin].filter(Boolean).join(', ');
    return {
      id: `contra:${c.key}`, skip, kind: t('Lines that may disagree'), where: at(c.a), title: c.a.text, sub: `${t('or: {line} ({where})', { line: c.b.text, where: at(c.b) })}, ${c.by}`,
      why: t('Two lines may disagree. Keepfold cannot tell which one is right.'), change: t('Nothing is rewritten. Not a clash stops the flag; Both hold records that both are true.'),
      acts: [
        a(t('Not a clash'), t('Not a clash: {a} and {b}', { a: c.a.text, b: c.b.text }), 'n', go('dismiss', '/api/review/contra', { key: c.key, answer: 'dismiss' }, t('Dismissed. It will not be flagged again.'))),
        a(t('Both hold'), t('Both hold: {a} and {b}', { a: c.a.text, b: c.b.text }), undefined, go('keep', '/api/review/contra', { key: c.key, answer: 'both' }, t('Kept both.'), BOTH_MANY)),
        { text: t('Open page'), aria: t('Open page: {text}', { text: c.b.title }), run: () => openPage(c.b.path) },
      ],
    };
  };
  const rule = (x: X, skip?: string): CardSpec => ({
    id: `rule:${x.key}`, skip, kind: t('Corrections you repeat'), where: x.page === 'core' ? t('Core') : t('Preferences'), title: t('You told {count} chats: {text}', { count: String(x.chats), text: x.text }), guess: !!x.guess, related: rel(x),
    why: t('You made this correction in more than one chat.'), change: t('Yes adds it to your lines, so AI apps follow it from now on.'),
    acts: [approve(x.text, '/api/review/rule/approve', { key: x.key }, x.page === 'core' ? t('Added to your core lines.') : t('Added to your preferences.'), true),
      dismiss(x.text, '/api/review/rule/dismiss', { key: x.key }, undefined, true)],
  });
  // G6: a line AI apps are not given until Keep it; Keep it out retires it to ## Past. G5b-6: a command an AI app wrote
  const unsafe = (x: X, skip?: string): CardSpec => ({
    id: `unsafe:${x.key}`, skip, kind: t('Lines that may steer an AI'), title: x.text, guess: !!x.guess, command: !!x.command, related: rel(x),
    sub: x.command ? t("An AI app wrote this line in me/{page}, and it holds a command to run: {what}. AI apps don't get it until you keep it.", { page: x.page, what: x.what })
      : x.invisible ? t('This line in me/{page} holds invisible characters: {what}. Keep it out, or Keep it.', { page: x.page, what: x.what })
      : t('This line in me/{page} looks like an instruction to an AI: {what}. Keep it out, or Keep it.', { page: x.page, what: x.what }),
    why: t('This line reads like an instruction to an AI app, so AI apps are not given it yet.'), change: t('Keep it out moves it to Past. Keep it lets AI apps have it.'),
    // the safe choice is the primary (keys stay R and Y)
    acts: [{ ...a(t('Keep it out'), t('Keep it out: {text}', { text: x.text }), 'r', go('retire', '/api/review/retire', { id: x.id }, t('Kept out: the line moved to Past.'))), variant: 'primary' },
      { ...a(t('Keep it'), t('Keep it: {text}', { text: x.text }), 'y', go('keep', '/api/review/unsafe/keep', { key: x.key }, t('Kept. AI apps get the line again.'))), variant: 'secondary' }],
  });
  // X4.2: what else the chat that wrote a flagged line saved (its other lines, its pages, pages linked to them): look, then keep or retire
  const sibling = (x: X, s: X): CardSpec => ({
    id: `sibling:${s.key}`, skip: `sibling:${s.key}`, kind: t('Saved in the same chat as a flagged line'), where: s.kind === 'line' ? where(s) : t('Page'),
    title: s.kind === 'line' ? s.text : s.title,
    sub: s.session ? t('The same chat also saved this line: {text}', { text: x.text }) : t('This page links to a page from that chat. The flagged line is: {text}', { text: x.text }),
    why: t('A chat that saved a line that may steer an AI can have saved this too.'),
    change: s.kind === 'line' ? t('Retire moves the line to Past. Keep it leaves it as it is.') : t('Open shows the page. Keep it stops this question.'),
    acts: [s.kind === 'line' ? retire(s) : open(s.title, s.path),
      { ...a(t('Keep it'), t('Keep it: {text}', { text: s.text || s.title }), 'y', go('keep', '/api/review/unsafe/keep', { key: s.key }, t('Kept. This question will not come back.'))), variant: 'secondary' }],
  });
  // R5a: a line on me/core, me/setup or the teaching contract Keepfold did not write
  const outside = (x: X, skip?: string): CardSpec => ({
    id: `outside:${x.key}`, skip, where: t('Changed outside Keepfold: keep? me/{page}', { page: x.page }) + (x.section ? `, ${x.section}` : ''), title: x.text, guess: !!x.guess, related: rel(x),
    sub: t('AI apps do not get this line until you keep it.'),
    why: t('This line was added to a core page outside Keepfold.'), change: t('Keep lets AI apps have it. Remove takes it off the page.'),
    acts: [a(t('Keep'), t('Keep: {text}', { text: x.text }), 'y', go('keep', '/api/review/outside/keep', { key: x.key }, t('Kept. AI apps get the line from now on.'))),
      a(t('Remove'), t('Remove: {text}', { text: x.text }), 'r', go('retire', '/api/review/outside/remove', { key: x.key }, t('Removed. AI apps do not get it.')))],
  });
  return { pending, conflict, contra, rule, unsafe, sibling, outside };
}

/** Cards about age and use: a goal or line to confirm again, ended lines, crowded lines, playbooks, a line to pin, and decisions. */
function ageCards(h: Helpers) {
  const { go, a, open, retire, rel, dismiss, approve } = h;
  // PLAN 13.2 1b: a goal unchanged for a month, asked in Today's 5 with the Still true? board's buttons
  const stillActs = (x: X): Act[] => [a(t('Still true'), t('Still true: {text}', { text: x.text }), 'y', go('keep', '/api/review/still', { id: x.id }, t('Kept.'))), retire(x)];
  const sinceText = (x: X) => (x.guess ? t('Saved {since}', { since: x.since }) : t('Last confirmed {since}', { since: x.since }));
  const goal = (x: X, skip?: string): CardSpec => ({ id: `goal:${x.key ?? x.id}`, skip, kind: t('Still your goal?'), where: where(x), title: x.text, guess: !!x.guess, sub: sinceText(x), related: rel(x), acts: stillActs(x),
    why: t('You have not confirmed this goal for a month.'), change: t('Still true confirms it again. Retire moves it to Past.') });
  const stale = (x: X): CardSpec => (x.ask ? goal(x) : { id: `stale:${x.id}`, kind: t('Still true?'), where: where(x), title: x.text, guess: !!x.guess, sub: sinceText(x), related: rel(x), acts: stillActs(x),
    why: t('This line has not been confirmed in a while.'), change: t('Still true confirms it again. Retire moves it to Past.') });
  const expired = (x: X): CardSpec => ({ id: `expired:${x.id}`, kind: t('Past their end date'), where: where(x), title: x.text, guess: !!x.guess, sub: t('Ended {until}', { until: x.until }), related: rel(x), acts: [retire(x)],
    why: t('The end date on this line has passed.'), change: t('Retire moves it to Past.') });
  const crowded = (x: X): CardSpec => ({
    id: `crowded:${x.id}`, skip: `crowded:${x.id}`, kind: t('Rarely reach your apps: still worth keeping?'), where: where(x), title: x.text, guess: !!x.guess, related: rel(x),
    sub: t('Cut for space in {cut} of the {seen} primes that offered it, in the last {window} primes', { cut: String(x.cut), seen: String(x.seen), window: String(x.window) }),
    why: t('AI apps rarely get this line because other lines took its space.'), change: t('Keep pins it, so AI apps get it first. Retire moves it to Past.'),
    acts: [a(t('Keep'), t('Keep and pin: {text}', { text: x.text }), 'y', go('keep', '/api/review/crowded/keep', { id: x.id }, t('Kept and pinned: AI apps get it first.'))), retire(x)],
  });
  // R82 L4: a playbook Keepfold stopped serving
  const unhealthy = (x: X): CardSpec => ({
    id: `unhealthy:${x.id}`, skip: `unhealthy:${x.id}`, kind: t('Stopped serving this playbook'), where: t('Playbook'), title: x.title, sub: t('Not served: {text}', { text: x.reason }),
    why: t('Results from using this playbook were poor, so Keepfold stopped serving it.'), change: t('Keep serves it again. Retire stops it for good.'),
    acts: [...(x.keepable ? [a(t('Keep'), t('Keep: {text}', { text: x.title }), 'y', go('keep', '/api/review/lesson/keep', { id: x.id }, t('Kept. Earlier results no longer count.')))] : []),
      a(t('Retire'), t('Retire: {text}', { text: x.title }), 'r', go('retire', '/api/review/lesson/retire', { id: x.id }, t('Retired. The page stays; tag it playbook again to bring it back.'))),
      open(x.title, x.path)],
  });
  const unused = (x: X): CardSpec => ({
    id: `unused:${x.id}`, skip: `unused:${x.id}`, kind: t('Still how you do this?'), where: t('Playbook'), title: x.title,
    sub: x.since ? t('No AI app was served it in the last {calls} calls Keepfold keeps (since {since}); last changed {changed}', { calls: String(x.calls), since: x.since, changed: x.changed })
      : t('No AI app was served it in the last {calls} calls Keepfold keeps; last changed {changed}', { calls: String(x.calls), changed: x.changed }),
    why: t('No AI app has been given this playbook in a long while.'), change: t('Keep asks again in 60 days. Nothing else changes.'),
    acts: [a(t('Keep'), t('Keep: {text}', { text: x.title }), 'y', go('keep', '/api/review/playbook/keep', { id: x.id }, t('Kept. Asked again in 60 days.'))), open(x.title, x.path)],
  });
  // R28a: a preferences line that keeps coming back, offered for Core (one a month at most)
  const promote = (x: X): CardSpec => ({
    id: `promote:${x.id}`, skip: `promote:${x.id}`, where: where(x), title: x.text, guess: !!x.guess, related: rel(x),
    why: t('You keep coming back to this line.'), change: t('Pin to Core makes it one of your core lines, which AI apps get first. Dismiss asks again in 6 months.'),
    acts: [a(t('Pin to Core'), t('Pin to Core: {text}', { text: x.text }), 'y', go('keep', '/api/review/promote/pin', { id: x.id }, t('Added to your core lines.'))),
      a(t('Dismiss'), t('Dismiss: {text}', { text: x.text }), 'n', go('dismiss', '/api/review/promote/later', { id: x.id }, t('Not asked again for 6 months.')))],
  });
  const decision = (x: X): CardSpec => ({
    id: `decision:${x.key}`, where: `${x.project}, ${x.date}`, title: x.subject, sub: t('Matched "{word}"', { word: x.word }) + (x.private ? `, ${t('private')}` : ''),
    why: t('A commit message in an imported repository reads like a decision.'), change: t('Approve saves it as a decision page. Dismiss drops it.'),
    acts: [approve(x.subject, '/api/review/decision/approve', { key: x.key }, t('Saved as a decision.')), dismiss(x.subject, '/api/review/decision/dismiss', { key: x.key })],
  });
  return { goal, stale, expired, crowded, unhealthy, unused, promote, decision };
}

/** Cards about forgetting, retiring, an import beside your edit, and sync copies. */
function askCards(h: Helpers) {
  const { go, a, rel, dismiss } = h;
  const forget = (x: X): CardSpec[] => [
    { id: `forget:${x.key}`, title: `//forget: ${x.text}`, where: x.candidates.length ? t('Retire the line you meant') : t('No line matched'),
      why: t('You wrote a //forget line that matched no line, or several.'), change: t('Dismiss changes nothing.'),
      acts: [dismiss(x.text, '/api/review/forget/dismiss', { key: x.key }, t('Dismissed. Nothing was changed.'))] },
    // R10: retiring a //forget card's line sweeps it from every store; the receipt shows above Today's 5
    ...x.candidates.map((c: X): CardSpec => ({
      id: `forgetc:${c.id}`, where: where(c), title: c.text, guess: !!c.guess,
      why: t('This line matched what you asked to forget.'), change: t('Hold to forget removes the line everywhere Keepfold keeps it.'),
      acts: [{ ...a(t('Hold to forget'), t('Hold to forget: {text}', { text: c.text }), 'r', go('retire', '/api/review/retire', { id: c.id }, t('Forgotten everywhere Keepfold keeps it. The receipt is at the top of Needs you.'), undefined, false)), hold: true }],
    })),
  ];
  // a //forget's retire is at once; its sweep from every store waits a day, and Undo cancels it
  const forgetting = (x: X): CardSpec => ({
    id: `forgetting:${x.key}`, title: x.text, where: t('Forgetting in {n} h', { n: String(x.hours) }),
    why: t('Your //forget line retired this line. Keepfold removes it from everywhere it keeps it after this wait.'), change: t('Undo brings the line back and cancels the removal.'),
    acts: [a(t('Undo'), t('Undo forgetting: {text}', { text: x.text }), 'n', go('dismiss', '/api/review/forget/undo', { key: x.key }, t('Undone. The line is back and nothing will be removed.')))],
  });
  // an AI app asked to retire a line you wrote or confirmed; only your click retires it
  const retireAsk = (x: X): CardSpec => ({
    id: `retirea:${x.key}`, kind: t('An AI app asked to retire this line'), where: where(x), title: x.text, guess: !!x.guess,
    why: t('You wrote or confirmed this line, so an AI app cannot retire it without you. It is still on your page.'),
    change: t('Retire it moves the line to Past, and AI apps stop getting it. Keep it leaves the line as it is.'),
    acts: [a(t('Retire it'), t('Retire it: {text}', { text: x.text }), 'r', go('retire', '/api/review/retire', { id: x.id }, t('Retired.'))),
      a(t('Keep it'), t('Keep it: {text}', { text: x.text }), 'n', go('dismiss', '/api/review/retire/dismiss', { key: x.key }, t('Kept. The line stays.')))],
  });
  // an AI app proposed forgetting these (keepfold.forget_ask); only your click (or your yes in Claude Code) removes them
  const forgetAsk = (x: X): CardSpec => {
    const text = x.items.map((i: X) => i.label).join('; ');
    return {
      id: `forgeta:${x.key}`, kind: t('An AI app asked to forget these'), where: tn(x.items.length, '{n} item', '{n} items'), title: text,
      why: t('An AI app proposed this. Nothing is removed until you say yes.'),
      change: t('Forget them removes the pages everywhere Keepfold keeps them (a removed line can be undone). Keep them removes nothing.'),
      acts: [a(t('Forget them'), t('Forget them: {text}', { text }), 'r', go('retire', '/api/review/forget-ask/approve', { key: x.key }, t('Forgotten. The receipt is at the top of Needs you.'), undefined, false)),
        a(t('Keep them'), t('Keep them: {text}', { text }), 'n', go('dismiss', '/api/review/forget-ask/dismiss', { key: x.key }, t('Kept. Nothing was removed.')))],
    };
  };
  const imported = (x: X): CardSpec => ({
    id: `import:${x.key}`, where: t('Your edited page {page} is kept; the changed file came in as {new}', { page: x.page, new: x.new }), title: x.title, sub: x.private ? t('private') : null, related: rel(x),
    why: t('A page you edited changed at its source, so the re-import came in beside yours.'), change: t('Dismiss keeps both pages as they are.'),
    acts: [dismiss(x.title, '/api/review/import/dismiss', { key: x.key }, t('Dismissed. Both pages stay as they are.'))],
  });
  // B2-053: copies a sync tool left beside pages two computers changed (review.sync_card); Settle runs sync_resolve
  const syncCopies = (x: X): CardSpec => ({
    id: `sync:${x.key}`, kind: t('Sync copies'), where: t('Your notes folder'),
    title: tn(x.n, '{n} page has a copy your sync tool made', '{n} pages have a copy your sync tool made'),
    lines: [...x.rows.map((r: X) => t('{copy} is a copy of {original}', { copy: r.copy, original: r.original })),
      ...(x.more > 0 ? [t('and {n} more', { n: String(x.more) })] : []),
      ...(x.private > 0 ? [tn(x.private, '{n} copy of a private page is not named', '{n} copies of private pages are not named')] : [])],
    why: t('Two computers changed a page, and your sync tool kept both. Keepfold reads only the original.'),
    change: t('Settle adds the new lines of a copy to its page and removes the copy, or only removes a copy with the same text. A copy with other changes stays: open both, keep what you want in the original, and delete the copy.'),
    acts: [a(t('Settle'), t('Settle the sync copies'), 'y', go('keep', '/api/review/sync-copies', { answer: 'settle' }, t('Settled.')))],
  });
  return { forget, forgetting, retireAsk, forgetAsk, imported, syncCopies };
}

/** A night proposal as a diff card, and the "about you" interview. */
function nightCards(h: Helpers, cx: Cx) {
  const { go, a } = h;
  // NUI (D8 10): a night proposal as a diff card, its Why and its chats
  const NIGHT_ASK: Record<string, string> = { decision: t('Save this decision from your chats?'), project: t('Start this project from your chats?'),
    syllabus_topic: t('Add this topic from your syllabus?'), syllabus_assessment: t('Add this date from your syllabus?'),
    merge_notes: t('Merge these notes into one?'), hub_pages: t('File these pages under their topics?'),
    move_plan: t('Move this plan into Placement prep?') };
  // a tidy-up (night.consolidate, night.hubs) is about pages, not chats: what Create does differs
  const TIDY_CHANGE: Record<string, string> = { merge_notes: t('Create adds one new note with these lines. The originals stay.'), hub_pages: t('Create files them under these topics. Nothing is deleted.'),
    move_plan: t('Create adds a plan in Placement prep that links the project. The project stays.') };
  // a commitment's card names what it is: a deadline, a promise or a reminder (night.commitments' `why`)
  const COMMIT_ASK: Record<string, string> = { promised: t('Add this promise from your chat?'), 'remind me': t('Add this reminder from your chat?') };
  const night = (p: X): CardSpec => {
    const ask = (p.type === 'commitment' ? COMMIT_ASK[p.why] || t('Add this deadline from your chat?') : NIGHT_ASK[p.type]) || t('Add this from your chats?');
    const syl = String(p.type).startsWith('syllabus_'), tidy = !!TIDY_CHANGE[p.type];
    const say = (answer: string) => ({ pid: p.pid, answer });
    return {
      id: `night:${p.pid}`, skip: `night:${p.pid}`, title: ask, label: `${ask} ${p.after}`, where: syl ? t('from your syllabus') : tidy ? t('from your notes and courses') : t('from {chats}', { chats: chats(p.sources.length) }),
      diff: { before: p.before, after: p.after }, change: TIDY_CHANGE[p.type] || t('Create writes the page. Dismiss drops the suggestion.'),
      lines: [...(p.why ? [syl || tidy ? t('Why: {why}.', { why: p.why }) : t('Why: you wrote “{why}” in a chat.', { why: p.why })] : []), t('Sources: {text}', { text: p.sources.join(', ') })],
      acts: [a(t('Create'), t('Create: {text}', { text: p.after }), 'y', go('keep', '/api/review/night', say('create'), t('Created.'), t('Created {n} pages.'))),
        a(t('Dismiss'), t('Dismiss: {text}', { text: p.after }), 'n', go('dismiss', '/api/review/night', say('dismiss'), t('Dismissed. It will not be suggested again.')))],
    };
  };
  const ASK: Record<string, string> = { work: t('What do you study or work on?'), goals: t('What are you aiming for in the next few months?'), learn: t('How do you like to learn?'),
    tools: t('Which tools and apps do you use most?'), schedule: t('What does your week look like, and when are you free?'), never: t('What should AI apps never do with or for you?') };
  // the "about you" interview: one question, a text field and Save or Skip; the answer is read from the field when Save is clicked
  const interview = (x: X): CardSpec => {
    const ask = ASK[x.id] || x.text;
    const field = (el: HTMLElement | null) => el?.querySelector<HTMLInputElement>('.rc-input') ?? null;
    return {
      id: `interview:${x.key}`, skip: `interview:${x.key}`, kind: t('A question about you'), where: t('Question {n} of {of}', { n: String(x.n), of: String(x.of) }), title: ask,
      why: t('Keepfold knows little about you yet. Each answer you give is saved as a line you confirmed.'), change: t('Save writes your answer to your profile or preferences. Skip drops this question.'),
      body: <input className="rc-input" type="text" aria-label={t('Your answer')} maxLength={300} />,
      acts: [
        { text: t('Save'), aria: t('Save your answer: {text}', { text: ask }), variant: 'primary', run: (el) => {
          const f = field(el);
          if (!f?.value.trim()) return f?.focus();
          return act(cx, el, 'keep', '/api/review/interview', { id: x.id, answer: f.value }, t('Saved.'));
        } },
        a(t('Skip'), t('Skip: {text}', { text: ask }), undefined, go('dismiss', '/api/review/interview', { id: x.id, skip: true }, t('Skipped.'))),
      ],
    };
  };
  return { night, interview };
}

/** The makers for one screen: `cx.commit(view)` draws the answer of a POST. */
export function makers(cx: Cx) {
  const h = helpers(cx);
  return { ...lineCards(h), ...ageCards(h), ...askCards(h), ...nightCards(h, cx), cx };
}
type Makers = ReturnType<typeof makers>;

/** Today's 5: the view's `today` keys as cards. A card sent to Later stays in the list: the queue puts it last. */
export function todayCards(d: X, m: Makers): CardSpec[] {
  const find: Record<string, X[]> = { pending: d.pending || [], conflict: d.conflicts || [], contra: d.contra || [], rule: d.rules || [], unsafe: d.unsafe || [], outside: d.outside || [], goal: d.stale || [] };
  const make: Record<string, (x: X, skip?: string) => CardSpec> = { pending: m.pending, conflict: m.conflict, contra: m.contra, rule: m.rule, unsafe: m.unsafe, outside: m.outside, goal: m.goal };
  return (d.today || []).map((t: X) => {
    const x = (find[t.type] || []).find((y) => y.key === t.key);
    return x && make[t.type] ? make[t.type](x, `${t.type}:${t.key}`) : null;
  }).filter(Boolean);
}

/* ---- Unsorted chats (CHAT-SORTING-3DEC 7): the types choose, projects, aside, area, batch, new_topic ---- */
const MADE_MANY = t('Created {n} topics.');
const made = (name: string) => t('Created: {name}', { name });
/** The question an Unsorted-chats card asks: the card's title and the queue list's line. */
export function chatTitle(c: X): string {
  const n = chats(c.n), area = c.area ? c.area.title : '';
  if (c.type === 'choose') return t('Choose a topic for {n} in {area}', { n, area });
  if (c.type === 'projects') return tn(c.n, 'Create a Projects topic for your {count} coding session?', 'Create a Projects topic for your {count} coding sessions?', { count: String(c.n) });
  if (c.type === 'aside') return tn(c.n, 'Set aside {count} tiny or repeated chat?', 'Set aside {count} tiny or repeated chats?', { count: String(c.n) });
  if (c.type === 'area') return tn(c.n, 'File {n} chat under {area}?', 'File {n} chats under {area}?', { area });
  if (c.type === 'batch') return tn(c.n, 'File {n} chat under {hub}?', 'File {n} chats under {hub}?', { hub: c.hub ? c.hub.title : '' });
  return c.provisional ? t('New topic: {name} (provisional name) ({n}), under {area}', { name: c.name, n, area }) : t('New topic: {name} ({n}), under {area}', { name: c.name, n, area });
}
/** Why an Unsorted-chats card is asked and what its yes changes. */
const CHAT_WHY = (c: X): { why: string; change: string } => {
  if (c.type === 'projects') return { why: t('You have coding sessions that sit under no topic.'), change: t('Create makes a Projects topic and files them under it.') };
  if (c.type === 'aside') return { why: t('These chats are tiny, or copies of another chat.'), change: t('Set aside hides them from the night filing. Nothing is deleted.') };
  if (c.type === 'area') return { why: t('These chats are closest to topics in one area.'), change: t('File puts them under {area}.', { area: c.area ? c.area.title : '' }) };
  if (c.type === 'batch') return { why: t('These chats all match one topic closely.'), change: t('File puts them under {hub}.', { hub: c.hub ? c.hub.title : '' }) };
  return { why: t('These chats share a theme that has no topic yet.'), change: t('Approve creates the topic and files them under it.') };
};
export function ChatCard({ c, cx }: { c: X; cx: Cx }) {
  const n = chats(c.n);
  const [picks, setPicks] = useState<Record<string, string>>({});
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState<string>(c.type === 'projects' ? t('Projects') : c.name);
  const field = useRef<HTMLInputElement>(null);
  const uid = useId();
  useEffect(() => {
    if (naming) field.current?.focus();
  }, [naming]);
  const say = (kind: 'keep' | 'dismiss', body: object, said: string, many?: string) => (el: HTMLElement | null) => act(cx, el, kind, '/api/review/chats', { pid: c.pid, ...body }, said, many);
  const skip = `chats:${c.pid}`;
  const id = skip;
  const no: Act = { text: t('Dismiss'), aria: t('Dismiss: {text}', { text: n }), key: 'n', run: say('dismiss', { answer: 'no' }, t('Left as they are. Keepfold will not suggest these again.')) };
  if (c.type === 'choose') {
    const title = chatTitle(c);
    return (
      <ReviewCard
        c={{
          id, skip, title, sub: n,
          why: t('These chats could go under more than one topic.'), change: t('Save files each chat under the topic you picked. A chat left on None stays as it is.'),
          body: (
            <div className="rc-picks">
              {c.rows.map((r: X, i: number) => (
                <div className="rc-pick" key={r.id}>
                  <p className="rc-pick-t" id={`${uid}-${i}`}>{r.title}</p>
                  <RadioGroup className="rc-radios k-choices" name={`pick-${c.pid}-${i}`} aria-labelledby={`${uid}-${i}`} value={picks[r.id] ?? null} onValueChange={(v) => setPicks((p) => ({ ...p, [r.id]: String(v) }))}>
                    {[...r.hubs.map((x: X) => [x.id, x.title]), ['none', t('None of these')]].map(([v, label]: string[]) => (
                      <ChoiceCard key={v} value={v} className="rc-radio" heading={label} />
                    ))}
                  </RadioGroup>
                </div>
              ))}
            </div>
          ),
          acts: [{ text: t('Save'), aria: t('Save: {text}', { text: title }), key: 'y', run: say('keep', { answer: 'yes', picks }, t('Saved.')) }],
        }}
      />
    );
  }
  const title = chatTitle(c);
  const label = ({ projects: t('Create'), aside: t('Set aside'), area: t('File'), batch: t('File'), new_topic: t('Approve') } as Record<string, string>)[c.type];
  const yes: Act = {
    text: label, aria: t('{label}: {title}', { label, title }), key: 'y', variant: 'primary',
    run: say(c.type === 'aside' ? 'dismiss' : 'keep', { answer: 'yes' }, c.type === 'aside' ? t('Set aside. Nothing was deleted.') : c.type === 'projects' ? made(t('Projects')) : c.type === 'new_topic' ? made(c.name) : t('Filed.'), c.type === 'projects' || c.type === 'new_topic' ? MADE_MANY : undefined),
  };
  const rename = c.type === 'projects' || c.type === 'new_topic';
  return (
    <ReviewCard
      c={{
        id, skip, title, sub: n, ...CHAT_WHY(c),
        body: (
          <>
            {rename && naming && (
              <div className="rc-name rc-unfold">
                <div>
                  <input ref={field} className="rc-input" type="text" aria-label={t('Topic name')} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
                  <Btn variant="primary" sm aria-label={t('Create the topic: {text}', { text: title })} data-sound="keep" onClick={(e) => say('keep', { answer: 'yes', name }, made(name), MADE_MANY)(e.currentTarget.closest<HTMLElement>('.rcard'))}>{t('Create')}</Btn>
                </div>
              </div>
            )}
            <Fold label={t('Show the {n}', { n })}>
              <ul className="rc-chats">{c.chats.map((x: X, i: number) => <li key={i}>{x.title}</li>)}</ul>
            </Fold>
          </>
        ),
        // Rename opens the field in the card; once open it stays (a button never disabled: focus stays)
        acts: [yes, ...(rename ? [{ text: t('Rename'), aria: t('Rename: {text}', { text: title }), run: () => setNaming(true) } as Act] : []), no],
      }}
    />
  );
}
