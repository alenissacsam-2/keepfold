// The Roll exit class (web/src/kit/animDone.ts): it must clear on animationend and on animationcancel, or the old digit sticks in its "out" state.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { onAnimationDone } from '../src/kit/animDone.ts';

for (const type of ['animationend', 'animationcancel']) {
  test(`${type} clears the out state once`, () => {
    const el = new EventTarget();
    let n = 0;
    onAnimationDone(el, () => n++);
    el.dispatchEvent(new Event(type));
    el.dispatchEvent(new Event(type));
    assert.equal(n, 1);
  });
}

test('cleanup removes both listeners', () => {
  const el = new EventTarget();
  let n = 0;
  onAnimationDone(el, () => n++)();
  el.dispatchEvent(new Event('animationend'));
  el.dispatchEvent(new Event('animationcancel'));
  assert.equal(n, 0);
});
