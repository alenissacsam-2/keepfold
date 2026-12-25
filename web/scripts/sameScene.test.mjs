// A brain blob the server sends again unchanged is the same scene, so the 3D stage keeps its engine (src/dash/brain/sameScene.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sameScene } from '../src/dash/brain/sameScene.ts';

const blob = (ids, title = 'Journal') => ({ version: 3, lobes: [{ id: 'a', title }], nodes: { ids, xyz: 'AAAA', lobe: 'AA', weight: 'AA' }, stem: { sites: [['x.test', 'news', 3]] } });

test('an equal blob is the same scene, whatever the lobe titles say', () => {
  assert.equal(sameScene(blob(['p/1']), JSON.parse(JSON.stringify(blob(['p/1'])))), true);
  assert.equal(sameScene(blob(['p/1']), blob(['p/1'], 'Journal, in Hindi')), true);
});

test('a new page, a moved stem or no blob is another scene', () => {
  assert.equal(sameScene(blob(['p/1']), blob(['p/1', 'p/2'])), false);
  assert.equal(sameScene(blob(['p/1']), { ...blob(['p/1']), stem: { sites: [['x.test', 'news', 4]] } }), false);
  assert.equal(sameScene(null, blob(['p/1'])), false);
});
