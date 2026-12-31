// The title and snippet helpers (src/title.ts): plain functions for what a page's day title, chat header and search hit say.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { marked, searchText, sentenceAround, splitChatHead, splitDayTitle } from '../src/title.ts';

const CHAT = '# What is a heap?\n\nTimeline: · Source: Perplexity · Date: 2026-09-02 · My turns only · AI answers\n\nWhen: 2026-09-02\nWho: me and Perplexity\n\n### 2026-09-02 13:30\n**Me:** What is a heap?\n\n### AI answers\n\n**AI:** Heap';

test('a day title names its day or month; any other title is not one', () => {
  assert.deepEqual(splitDayTitle('Journal 2026-12-22'), { kind: 'journal', day: '2026-12-22', priv: false });
  assert.deepEqual(splitDayTitle('Browsing 2026-12-22 (private)'), { kind: 'browsing', day: '2026-12-22', priv: true });
  assert.deepEqual(splitDayTitle('Calendar 2026-11'), { kind: 'calendar', day: '2026-11', priv: false });
  assert.equal(splitDayTitle('Calendar 2026-11-02'), null);
  assert.equal(splitDayTitle('Journal 2026-12'), null);
  assert.equal(splitDayTitle('Journal of a heap'), null);
});

test('a chat page loses its Timeline, When and Who lines and says whether it holds only your turns', () => {
  const { head, body } = splitChatHead(CHAT);
  assert.deepEqual(head, { mine: true });
  assert.ok(!/Timeline:|When:|Who:/.test(body));
  assert.ok(body.includes('**Me:** What is a heap?'));
  assert.equal(splitChatHead('# My note\n\nWho: asked me later').head, null);
  assert.equal(splitChatHead('Timeline: Source: Claude Code · Date: 2026-12-01\nWhen: x\nWho: me and Claude Code\nbody').head.mine, false);
});

test('a search hit reads the sentence that matched, never the header lines', () => {
  const text = searchText(CHAT);
  assert.ok(!/Timeline|Source|Perplexity|\*\*/.test(text));
  assert.equal(sentenceAround(text, ['heap']), 'What is a heap?');
  assert.equal(searchText('- 2026-09-02 chat-2026-09-02-what-is-a-heap-bd0efe What is a heap?'), 'What is a heap?'); // a digest line
  assert.equal(sentenceAround('One. Two three four. Five.', ['three']), 'Two three four.');
  assert.equal(sentenceAround('Intro. Water and CO2 make glucose, F = ma too. End.', ['co2']), 'Water and CO2 make glucose, F = ma too.'); // the note's own case, only the match is blind
  assert.equal(sentenceAround('nothing here', ['zzz']), '');
  const long = sentenceAround('alpha '.repeat(40) + 'needle ' + 'omega '.repeat(40), ['needle'], 60);
  assert.ok(long.includes('needle') && long.length <= 64 && long.startsWith('…') && long.endsWith('…'));
});

test('the matched words are marked, whatever their case', () => {
  assert.deepEqual(marked('What is a Heap? heap', ['heap']), [{ s: 'What is a ', hit: false }, { s: 'Heap', hit: true }, { s: '? ', hit: false }, { s: 'heap', hit: true }]);
  assert.deepEqual(marked('a (b)', ['(b)']), [{ s: 'a ', hit: false }, { s: '(b)', hit: true }]);
  assert.deepEqual(marked('plain', []), [{ s: 'plain', hit: false }]);
});
