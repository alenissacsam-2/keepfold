// solar.ts against published sun times. Source: the U.S. Naval Observatory's Astronomical Applications
// API (https://aa.usno.navy.mil/api/rstt/oneday?date=...&coords=lat,lon&tz=...), read on 20 Dec 2026. NOAA's
// own calculator (gml.noaa.gov/grad/solcalc) has no API; USNO is the other authority and the two agree to
// the minute. Rise and set are the sun's centre at -0.833 degrees (refraction plus the disc); the transit
// is the noon time, and the noon altitude is 90 - |latitude - declination| at the solstice's 23.44 degrees.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CITIES, CITY_IDS, cityPlace } from '../src/cities.ts';
import { layerOpacities, setSkyChoice, shown, skyWeights, solarAltitude } from '../src/solar.ts';

const PLACES = { Delhi: [28.61, 77.21, 5.5], Kochi: [9.93, 76.27, 5.5], London: [51.51, -0.13] };
// [place, date, UTC offset hours, rise, transit, set] as USNO printed them (local clock)
const ROWS = [
  ['Delhi', '2026-06-21', 5.5, '05:24', '12:23', '19:22'],
  ['Delhi', '2026-12-21', 5.5, '07:09', '12:19', '17:29'],
  ['Kochi', '2026-06-21', 5.5, '06:06', '12:27', '18:48'],
  ['Kochi', '2026-12-21', 5.5, '06:36', '12:23', '18:09'],
  ['London', '2026-06-21', 1, '04:43', '13:02', '21:22'],
  ['London', '2026-12-21', 0, '08:04', '11:59', '15:53'],
];
const TOLERANCE_MIN = 3;
const SUN_CENTRE_AT_RISE = -0.833;

const minutes = (hhmm) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3));
const at = (date, offset, localMinutes) => new Date(Date.parse(`${date}T00:00:00Z`) + (localMinutes - offset * 60) * 60_000);
const alt = (name, date, offset, m) => solarAltitude(at(date, offset, m), PLACES[name][0], PLACES[name][1]);

/** The local minute (to 1/100) in [from, to] where the altitude crosses `level`, by bisection. */
function crossing(name, date, offset, from, to, level) {
  let [lo, hi] = [from, to];
  const rising = alt(name, date, offset, hi) > alt(name, date, offset, lo);
  for (let i = 0; i < 40; i++) {
    const mid = (lo + hi) / 2;
    const above = alt(name, date, offset, mid) > level;
    if (above === rising) hi = mid;
    else lo = mid;
  }
  return (lo + hi) / 2;
}

/** The local minute of the highest sun in [from, to], by ternary search. */
function peak(name, date, offset, from, to) {
  let [lo, hi] = [from, to];
  for (let i = 0; i < 60; i++) {
    const a = lo + (hi - lo) / 3;
    const b = hi - (hi - lo) / 3;
    if (alt(name, date, offset, a) < alt(name, date, offset, b)) lo = a;
    else hi = b;
  }
  return (lo + hi) / 2;
}

for (const [name, date, offset, rise, transit, set] of ROWS) {
  const lat = PLACES[name][0];
  const decl = date.startsWith('2026-06') ? 23.44 : -23.44;
  test(`${name} ${date}: sunrise, sunset, noon time and noon altitude`, () => {
    const noon = minutes(transit);
    const gotRise = crossing(name, date, offset, noon - 720, noon, SUN_CENTRE_AT_RISE);
    const gotSet = crossing(name, date, offset, noon, noon + 720, SUN_CENTRE_AT_RISE);
    const gotNoon = peak(name, date, offset, noon - 60, noon + 60);
    assert.ok(Math.abs(gotRise - minutes(rise)) <= TOLERANCE_MIN, `sunrise ${gotRise} vs ${rise}`);
    assert.ok(Math.abs(gotSet - minutes(set)) <= TOLERANCE_MIN, `sunset ${gotSet} vs ${set}`);
    assert.ok(Math.abs(gotNoon - noon) <= TOLERANCE_MIN, `noon ${gotNoon} vs ${transit}`);
    const want = 90 - Math.abs(lat - decl);
    assert.ok(Math.abs(alt(name, date, offset, gotNoon) - want) < 0.15, `noon altitude ${alt(name, date, offset, gotNoon)} vs ${want}`);
  });
}

test('the phases follow the bands, rising and setting', () => {
  const place = [28.61, 77.21];
  const date = '2026-12-21';
  const phaseAt = (m) => {
    const w = skyWeights(at(date, 5.5, m), place);
    return Object.keys(w).find((k) => w[k] === Math.max(...Object.values(w)));
  };
  assert.equal(phaseAt(3 * 60), 'night'); // deep night
  assert.equal(phaseAt(6 * 60 + 40), 'dawn'); // about -3 degrees, rising
  assert.equal(phaseAt(12 * 60 + 20), 'day');
  assert.equal(phaseAt(17 * 60 + 50), 'dusk'); // about +1 degree, setting
  assert.equal(phaseAt(22 * 60), 'night');
  // the weights always add up to one, and never mix more than two phases
  for (let m = 0; m < 1440; m += 7) {
    const w = Object.values(skyWeights(at(date, 5.5, m), place));
    assert.ok(Math.abs(w.reduce((a, b) => a + b) - 1) < 1e-9);
    assert.ok(w.filter((x) => x > 0).length <= 2);
  }
});

test('the same altitude is dawn rising and dusk setting', () => {
  const place = [51.51, -0.13];
  const rising = skyWeights(at('2026-03-20', 0, 6 * 60 + 5), place); // sun at about 0 degrees, rising
  const setting = skyWeights(at('2026-03-20', 0, 18 * 60 + 15), place);
  assert.equal(rising.dawn, 1);
  assert.equal(setting.dusk, 1);
});

test('the stacked layers composite to exactly the weights', () => {
  const order = ['dawn', 'day', 'dusk', 'night'];
  for (const w of [{ dawn: 0.3, day: 0.7, dusk: 0, night: 0 }, { dawn: 0, day: 0, dusk: 0.25, night: 0.75 }, { dawn: 1, day: 0, dusk: 0, night: 0 }, { dawn: 0, day: 0, dusk: 0, night: 1 }]) {
    const o = layerOpacities(w);
    order.forEach((p, i) => {
      const seen = o[p] * order.slice(i + 1).reduce((acc, q) => acc * (1 - o[q]), 1);
      assert.ok(Math.abs(seen - w[p]) < 1e-9, `${p} of ${JSON.stringify(w)}`);
    });
  }
});

const dominant = (w) => Object.keys(w).find((k) => w[k] === Math.max(...Object.values(w)));

test('Delhi in December: a warm morning, blue midday, lavender afternoon and evening, night', () => {
  const place = [28.61, 77.21];
  const at12 = (h) => skyWeights(at('2026-12-21', 5.5, h * 60), place);
  assert.equal(dominant(at12(7)), 'dawn');
  assert.equal(at12(9).dawn, 1);
  assert.equal(at12(12).day, 1);
  assert.ok(at12(15).dusk >= 0.4, 'a lavender afternoon by 15:00'); // about 25 degrees, setting: half dusk
  assert.equal(at12(16).dusk, 1);
  assert.equal(at12(17).dusk, 1);
  assert.equal(at12(21).night, 1);
  // each band lasts at least two hours: dawn to 9:30, day 10:30-14:00, dusk 15:30 to dark
  assert.equal(at12(10.5).day > 0.5 ? 'day' : 'dawn', 'day');
  assert.equal(at12(14).day, 1);
});

test('London in December never skips the day, though the sun peaks near 15 degrees', () => {
  const place = [51.51, -0.13];
  const seen = new Set();
  for (let m = 0; m < 1440; m += 10) seen.add(dominant(skyWeights(at('2026-12-21', 0, m), place)));
  assert.ok(seen.has('day') && seen.has('dawn') && seen.has('dusk'), [...seen].join());
  assert.equal(dominant(skyWeights(at('2026-12-21', 0, 12 * 60), place)), 'day');
});

test('Light mode shows dusk at night, never the midday blue; Dark is always night', () => {
  const place = [28.61, 77.21];
  const doc = { documentElement: { dataset: { theme: 'light' } } };
  globalThis.document = doc;
  const night = at('2026-12-21', 5.5, 21 * 60);
  assert.equal(dominant(shown(night, null, place)), 'dusk');
  assert.equal(shown(at('2026-12-21', 5.5, 12 * 60), null, place).day, 1);
  doc.documentElement.dataset.theme = 'dark';
  assert.equal(shown(at('2026-12-21', 5.5, 12 * 60), null, place).night, 1);
  delete globalThis.document;
});

test('the city table: ids are unique, places are real, Indian cities are there, an unknown id has no place', () => {
  const ids = CITIES.map((c) => c.id);
  assert.equal(new Set(ids).size, ids.length);
  assert.deepEqual(ids, CITY_IDS);
  for (const c of CITIES) assert.ok(Math.abs(c.lat) <= 90 && Math.abs(c.lon) <= 180 && /^[a-z-]+$/.test(c.id), c.id);
  for (const id of ['delhi', 'mumbai', 'kochi', 'thiruvananthapuram', 'chennai', 'kolkata']) assert.ok(CITIES.find((c) => c.id === id)?.india, id);
  assert.deepEqual(cityPlace('kochi'), [9.93, 76.27]);
  assert.equal(cityPlace(''), undefined);
  assert.equal(cityPlace('atlantis'), undefined);
});

test('a city of its own moves the sun: Kochi is up at 06:40 IST on the shortest day, Delhi is still in the dark', () => {
  const t = at('2026-12-21', 5.5, 6 * 60 + 40);
  const [kochi, delhi] = [cityPlace('kochi'), cityPlace('delhi')];
  assert.ok(solarAltitude(t, ...kochi) > 0 && solarAltitude(t, ...delhi) < -3);
  assert.ok(skyWeights(t, kochi).night < skyWeights(t, delhi).night);
});

test('setSkyChoice takes any text without throwing (a bad pin follows the clock, a bad city is the zone)', () => {
  setSkyChoice('night', 'kochi');
  setSkyChoice('bogus', 'atlantis');
  setSkyChoice('clock', '');
});
