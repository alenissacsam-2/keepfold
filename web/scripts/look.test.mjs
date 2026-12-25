// The look choices as data: the Brain's (parse and pack, beside the render quality in one stored object), the app's (Appearance), the sound options, and
// the media override of a stylesheet rule. Imported straight from the source (no DOM).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LOOK_DEFAULT, packLook, parseLook, lookStyle } from '../src/dash/brain/lookrules.ts';
import { PREFS_DEFAULT, overrideText, packPrefs, parsePrefs } from '../src/prefsrules.ts';
import { SOUND_NAMES, VOLUMES, createEngine, parseOpts } from '../src/sound.ts';

test('the Brain look: an empty key is squares in Spectrum, all labels, websites shown; bad values fall back', () => {
  assert.deepEqual(parseLook(null), LOOK_DEFAULT);
  assert.deepEqual(LOOK_DEFAULT, { shape: 'square', tone: 'spectrum', labels: 'atlas', sites: true, ground: 'night', glow: 'normal', size: 'normal', spread: 'normal', spin: true });
  assert.equal(parseLook('{"tone":"ember"}').tone, 'spectrum'); // the removed orange theme reads as the default
  assert.deepEqual(parseLook('{"shape":"cube","tone":"neon","labels":"hover","sites":"yes"}'), LOOK_DEFAULT);
  assert.deepEqual(parseLook('not json'), LOOK_DEFAULT);
  assert.deepEqual(parseLook('{"shape":"square","tone":"white","labels":"clusters","sites":false}'), { shape: 'square', tone: 'white', labels: 'clusters', sites: false, ground: 'night', glow: 'normal', size: 'normal', spread: 'normal', spin: true });
});

test('packing a look keeps the quality that store.ts keeps in the same object, and drops a key at its default', () => {
  const raw = packLook('{"quality":"high"}', { ...LOOK_DEFAULT, shape: 'dot', sites: false });
  assert.deepEqual(JSON.parse(raw), { quality: 'high', shape: 'dot', sites: false });
  assert.deepEqual(JSON.parse(packLook(raw, LOOK_DEFAULT)), { quality: 'high' });
  assert.equal(packLook('{"shape":"dot"}', LOOK_DEFAULT), null); // nothing left: the key is removed
  assert.equal(packLook('garbage', LOOK_DEFAULT), null);
  assert.deepEqual(lookStyle({ ...LOOK_DEFAULT, tone: 'white' }), { shape: 'square', tone: 'white', labels: 'atlas', sites: true, nodeGlow: 0.3, bloom: 0.35, nodeScale: 1, spread: 1 });
});

test('the app look: only what differs from the default is stored, bad values are the default', () => {
  assert.equal(packPrefs(PREFS_DEFAULT), null);
  assert.deepEqual(JSON.parse(packPrefs({ ...PREFS_DEFAULT, accent: 'moss', size: '130' })), { accent: 'moss', size: '130' });
  assert.deepEqual(parsePrefs('{"accent":"moss","size":"130","motion":"off"}'), { ...PREFS_DEFAULT, accent: 'moss', size: '130', motion: 'off' });
  assert.deepEqual(parsePrefs('{"accent":"neon","size":"200","corners":3}'), PREFS_DEFAULT);
  assert.deepEqual(parsePrefs(null), PREFS_DEFAULT);
});

test('a rule written for the computer\'s preference is answered from the choice; others are left alone', () => {
  const on = { motion: true, transparency: false };
  assert.equal(overrideText('(prefers-reduced-motion: reduce)', on), '(width >= 0px)');
  assert.equal(overrideText('(prefers-reduced-motion)', on), '(width >= 0px)');
  assert.equal(overrideText('(prefers-reduced-motion: no-preference)', on), '(width < 0px)'); // a no-preference rule must stop applying
  assert.equal(overrideText('(prefers-reduced-transparency: reduce), (prefers-contrast: more)', on), '(prefers-reduced-transparency: reduce), (prefers-contrast: more)');
  assert.equal(overrideText('(prefers-reduced-transparency: reduce), (prefers-contrast: more)', { motion: false, transparency: true }), '(width >= 0px), (prefers-contrast: more)');
  assert.equal(overrideText('(prefers-reduced-motion: reduce) and (min-width: 600px)', on), '(width >= 0px) and (min-width: 600px)');
  assert.equal(overrideText('(prefers-reduced-motion: reduce)', { motion: false, transparency: false }), '(prefers-reduced-motion: reduce)');
});

test('sound options: a bad volume is full, unknown names are dropped, and the engine obeys the volume and the chosen sounds', () => {
  assert.deepEqual(parseOpts(null), { volume: 1, off: [] });
  assert.deepEqual(parseOpts('{"volume":0.5,"off":["tap","nope","error"]}'), { volume: 0.5, off: ['tap', 'error'] });
  assert.deepEqual(parseOpts('{"volume":0.33}'), { volume: 1, off: [] });
  assert.deepEqual([...VOLUMES], [0.25, 0.5, 0.75, 1]);
  assert.deepEqual(SOUND_NAMES, ['keep', 'skip', 'tap', 'voice', 'error']);

  const gains = [];
  const ctx = {
    currentTime: 0, sampleRate: 8000, state: 'running', destination: {},
    createGain: () => ({ gain: { value: 0, setValueAtTime: (v) => gains.push(v), exponentialRampToValueAtTime() {} }, connect() {}, disconnect() {} }),
    createDynamicsCompressor: () => ({ threshold: {}, knee: {}, ratio: {}, attack: {}, release: {}, connect() {} }),
    createBuffer: () => ({ getChannelData: () => new Float32Array(8) }),
    createOscillator: () => ({ type: '', frequency: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {}, start() {}, stop() {} }),
    createBufferSource: () => ({ connect() {}, start() {}, stop() {} }),
    createBiquadFilter: () => ({ Q: {}, frequency: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} }),
  };
  let volume = 1;
  const off = new Set();
  const e = createEngine({ make: () => ctx, hidden: () => false, mode: () => 'subtle', volume: () => volume, plays: (n) => !off.has(n) });
  e.unlock();
  assert.equal(e.play('keep'), true);
  volume = 0.5;
  off.add('tap');
  assert.equal(e.play('tap'), false); // not one of the chosen sounds
  assert.equal(e.play('skip'), true);
  const master = gains.filter((g) => g > 0.1 && g < 0.9);
  assert.ok(master.includes(0.4) && master.includes(0.2), String(master)); // subtle 0.4, then half of it
});

test('the sky pin and the city are stored only when chosen, and a bad pin or an unknown city is the default', () => {
  assert.equal(packPrefs({ ...PREFS_DEFAULT }), null);
  assert.deepEqual(JSON.parse(packPrefs({ ...PREFS_DEFAULT, skyPin: 'night', city: 'kochi' })), { skyPin: 'night', city: 'kochi' });
  assert.deepEqual(parsePrefs('{"skyPin":"dusk","city":"thiruvananthapuram"}'), { ...PREFS_DEFAULT, skyPin: 'dusk', city: 'thiruvananthapuram' });
  assert.deepEqual(parsePrefs('{"skyPin":"noon","city":"atlantis"}'), PREFS_DEFAULT);
  assert.equal(PREFS_DEFAULT.skyPin, 'clock');
});

test('the Brain ground: night by default, vellum is kept, a bad value is night', () => {
  assert.equal(parseLook(null).ground, 'night');
  assert.equal(parseLook('{"ground":"vellum"}').ground, 'vellum');
  assert.equal(parseLook('{"ground":"paper"}').ground, 'night');
  assert.deepEqual(JSON.parse(packLook('{"quality":"high"}', { ...LOOK_DEFAULT, ground: 'vellum' })), { quality: 'high', ground: 'vellum' });
  assert.equal(packLook('{"ground":"vellum"}', LOOK_DEFAULT), null);
  assert.deepEqual(lookStyle({ ...LOOK_DEFAULT, ground: 'vellum' }), lookStyle(LOOK_DEFAULT)); // the engine never sees it
});

test('the Brain page\'s Look menu: glow, size, spread and turning are kept when they differ, bad values are the default, and the engine gets numbers', () => {
  const l = parseLook('{"glow":"more","size":"less","spread":"more","spin":false}');
  assert.deepEqual([l.glow, l.size, l.spread, l.spin], ['more', 'less', 'more', false]);
  assert.deepEqual(parseLook('{"glow":"loud","size":3,"spread":null,"spin":"no"}'), LOOK_DEFAULT);
  assert.deepEqual(JSON.parse(packLook('{"quality":"low"}', l)), { quality: 'low', glow: 'more', size: 'less', spread: 'more', spin: false });
  assert.equal(packLook(packLook(null, l), LOOK_DEFAULT), null); // Reset drops them all
  const st = lookStyle(l);
  assert.ok(st.nodeGlow > lookStyle(LOOK_DEFAULT).nodeGlow && st.nodeScale < 1 && st.spread > 1);
  assert.equal('spin' in st, false); // the turning goes to the engine's setSpin, not its style
});
