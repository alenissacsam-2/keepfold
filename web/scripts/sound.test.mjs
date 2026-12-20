// sound.ts against a fake AudioContext: the lengths of the five sounds, the modes, the gesture rule, the
// compressor on the master bus, and silence while the page is hidden. No audio is played.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CLICK, LEVEL, SOUNDS, createEngine, soundMs } from '../src/sound.ts';

function fakeContext(log) {
  const param = () => ({ value: 0, setValueAtTime() {}, exponentialRampToValueAtTime() {} });
  const node = (kind, extra = {}) => ({ kind, connect(to) { log.connects.push([kind, to.kind]); return to; }, disconnect() {}, ...extra });
  return {
    state: 'running', currentTime: 10, sampleRate: 8000, destination: node('destination'),
    resume() { log.resumed++; },
    createGain: () => node('gain', { gain: param() }),
    createDynamicsCompressor: () => node('compressor', { threshold: param(), knee: param(), ratio: param(), attack: param(), release: param() }),
    createBiquadFilter: () => node('filter', { Q: param(), frequency: param() }),
    createBuffer: (_c, n) => ({ getChannelData: () => new Float32Array(n) }),
    createOscillator: () => { const o = node('osc', { frequency: param(), start(t) { o.t0 = t; }, stop(t) { o.t1 = t; } }); log.voices.push(o); return o; },
    createBufferSource: () => { const o = node('noise', { start(t) { o.t0 = t; }, stop(t) { o.t1 = t; } }); log.voices.push(o); return o; },
  };
}
function rig({ mode = 'subtle', hidden = false } = {}) {
  const log = { made: 0, resumed: 0, voices: [], connects: [] };
  const state = { mode, hidden };
  const engine = createEngine({ make: () => { log.made++; return fakeContext(log); }, hidden: () => state.hidden, mode: () => state.mode });
  return { engine, log, state };
}

test('the five sounds are as long as the brief says', () => {
  const range = { tap: [20, 30], keep: [140, 180], skip: [65, 85], voice: [90, 120], error: [120, 140] };
  for (const [name, [lo, hi]] of Object.entries(range)) {
    const ms = soundMs(name);
    assert.ok(ms >= lo && ms <= hi, `${name} is ${ms} ms, wanted ${lo}-${hi}`);
  }
  assert.ok(CLICK.dur * 1000 < 20); // the tactile click never makes a sound longer
});

test('keep is a dyad: two notes', () => {
  assert.equal(SOUNDS.keep.filter((v) => v.kind === 'tone').length, 2);
});

test('the scheduled voices end when the sound ends (stop = start + length, plus a 10 ms guard)', () => {
  const { engine, log } = rig();
  engine.unlock();
  for (const name of Object.keys(SOUNDS)) {
    log.voices.length = 0;
    assert.equal(engine.play(name), true);
    const end = Math.max(...log.voices.map((v) => v.t1)) - 0.01 - 10.005;
    assert.ok(Math.abs(end * 1000 - soundMs(name)) < 0.5, `${name} ends at ${end * 1000} ms`);
  }
});

test('no AudioContext before a gesture; one after, built once, with the compressor on the master bus', () => {
  const { engine, log } = rig();
  assert.equal(engine.play('tap'), false);
  assert.equal(log.made, 0);
  engine.unlock();
  assert.equal(engine.play('tap'), true);
  engine.play('keep');
  assert.equal(log.made, 1);
  assert.ok(log.connects.some(([a, b]) => a === 'gain' && b === 'compressor'));
  assert.ok(log.connects.some(([a, b]) => a === 'compressor' && b === 'destination'));
  assert.ok(!log.connects.some(([a, b]) => a === 'gain' && b === 'destination')); // nothing bypasses it
});

test('Off is silent and builds nothing; Tactile adds the click to a press and is louder', () => {
  const off = rig({ mode: 'off' });
  off.engine.unlock();
  assert.equal(off.engine.play('keep'), false);
  assert.equal(off.log.made, 0);
  const subtle = rig();
  subtle.engine.unlock();
  subtle.engine.play('tap');
  const tactile = rig({ mode: 'tactile' });
  tactile.engine.unlock();
  tactile.engine.play('tap');
  tactile.engine.play('error');
  assert.equal(subtle.log.voices.length, 1);
  assert.equal(tactile.log.voices.length, 3); // tap + click, then error (no click)
  assert.ok(LEVEL.off === 0 && LEVEL.subtle < LEVEL.tactile);
});

test('a hidden page is silent; the mode is read at every play', () => {
  const { engine, log, state } = rig();
  engine.unlock();
  state.hidden = true;
  assert.equal(engine.play('keep'), false);
  assert.equal(log.made, 0);
  state.hidden = false;
  assert.equal(engine.play('keep'), true);
  state.mode = 'off';
  assert.equal(engine.play('keep'), false);
});

test('a suspended context is resumed from the gesture', () => {
  const { engine, log } = rig();
  engine.unlock();
  engine.play('tap');
  engine.context.state = 'suspended';
  engine.play('tap');
  assert.equal(log.resumed, 1);
});
