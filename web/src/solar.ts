// The sky follows the sun. solarAltitude is NOAA's general solar position (the spreadsheet behind
// gml.noaa.gov/grad/solcalc: equation of time and declination from the fractional year, then the hour
// angle). The bands: Night below -12 degrees, Dawn -6..+20 rising, Day above +30, Dusk +20..-6 setting;
// between two bands the sky is a blend of both. So the sky changes through the day: a warm morning,
// blue midday, a lavender afternoon and evening. Erasable TypeScript only: node --test runs this file as is.

import { cityPlace } from './cities.ts';

type SkyPhase = 'dawn' | 'day' | 'dusk' | 'night';
type SkyWeights = Record<SkyPhase, number>;
const PHASES: SkyPhase[] = ['dawn', 'day', 'dusk', 'night'];

const RAD = Math.PI / 180;

/** Sun altitude in degrees above the horizon (no refraction) at `date`, for a place in degrees (east positive). */
export function solarAltitude(date: Date, lat: number, lon: number): number {
  const year = date.getUTCFullYear();
  const jan1 = Date.UTC(year, 0, 1);
  const daysInYear = (Date.UTC(year + 1, 0, 1) - jan1) / 86_400_000;
  const g = (2 * Math.PI * ((date.getTime() - jan1) / 86_400_000 - 0.5)) / daysInYear; // NOAA: (day of year - 1 + (hour - 12) / 24)
  const eqTime =
    229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g));
  const decl =
    0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) +
    0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
  const utcMinutes = date.getUTCHours() * 60 + date.getUTCMinutes() + date.getUTCSeconds() / 60;
  const hourAngle = (utcMinutes + eqTime + 4 * lon) / 4 - 180; // true solar time in degrees from solar noon
  const sin =
    Math.sin(lat * RAD) * Math.sin(decl) + Math.cos(lat * RAD) * Math.cos(decl) * Math.cos(hourAngle * RAD);
  return Math.asin(Math.min(1, Math.max(-1, sin))) / RAD;
}

// The main city of an IANA zone (lat, lon). A zone that is not here falls back to its UTC offset.
// shortcut: one city per zone until the learner picks their own (Appearance, cities.ts).
const CITIES: Record<string, [number, number]> = {
  'Asia/Kolkata': [28.61, 77.21], // Delhi: India's zone, nearest the IST meridian of its big cities
  'Asia/Calcutta': [28.61, 77.21],
  'Europe/London': [51.51, -0.13],
  'America/New_York': [40.71, -74.01],
  'America/Los_Angeles': [34.05, -118.24],
  'Europe/Berlin': [52.52, 13.4],
  'Asia/Tokyo': [35.68, 139.69],
  'Australia/Sydney': [-33.87, 151.21],
};
const FALLBACK_LAT = 30; // mid-latitude: a sensible day length for a zone we do not know

/** Where the sun is measured from: the zone's main city, else the zone's standard UTC offset at the equator-ish default. */
function placeFor(zone: string, now: Date): [number, number] {
  const city = CITIES[zone];
  if (city) return city;
  const offsetEast = (d: Date) => -d.getTimezoneOffset() / 60; // hours east of UTC
  const year = now.getFullYear();
  const standard = Math.min(offsetEast(new Date(year, 0, 1)), offsetEast(new Date(year, 6, 1))); // DST adds an hour
  return [FALLBACK_LAT, standard * 15];
}

const zoneNow = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return '';
  }
};

/** How much of each phase is showing, 0..1, summing to 1 (at most two are non-zero). */
export function skyWeights(now: Date = new Date(), place?: [number, number]): SkyWeights {
  const [lat, lon] = place ?? placeFor(zoneNow(), now);
  const alt = solarAltitude(now, lat, lon);
  const rising = solarAltitude(new Date(now.getTime() + 60_000), lat, lon) >= alt;
  const w: SkyWeights = { dawn: 0, day: 0, dusk: 0, night: 0 };
  // Day starts at +30 degrees and dawn ends 10 below it. Where the sun never gets that high (London in
  // December peaks near 15), the thresholds shrink to 80% of the noon altitude so the peak hours still reach day.
  // shortcut: the noon altitude ignores the equation of time (under a degree of error), fine for a sky colour.
  const noon = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 12) - lon * 4 * 60_000);
  const dayFrom = Math.max(3, Math.min(30, 0.8 * solarAltitude(noon, lat, lon)));
  const dawnTo = (dayFrom * 2) / 3;
  const mix = (a: SkyPhase, b: SkyPhase, from: number, to: number) => {
    const t = Math.min(1, Math.max(0, (alt - from) / (to - from)));
    w[a] = 1 - t;
    w[b] = t;
  };
  if (rising) {
    if (alt < -12) w.night = 1;
    else if (alt < -6) mix('night', 'dawn', -12, -6);
    else if (alt <= dawnTo) w.dawn = 1;
    else if (alt < dayFrom) mix('dawn', 'day', dawnTo, dayFrom);
    else w.day = 1;
  } else if (alt > dayFrom) w.day = 1;
  else if (alt > dawnTo) mix('dusk', 'day', dawnTo, dayFrom);
  else if (alt >= -6) w.dusk = 1;
  else if (alt > -12) mix('night', 'dusk', -12, -6);
  else w.night = 1;
  return w;
}

/** Opacities for the four stacked layers (dawn at the bottom) that composite to exactly `w`: each layer is its share of the sum so far. */
export function layerOpacities(w: SkyWeights): SkyWeights {
  let sum = 0;
  const out = { ...w };
  for (const p of PHASES) {
    sum += w[p];
    out[p] = sum > 0 ? w[p] / sum : 0;
  }
  return out;
}

// `?sky=` is read once, when this module loads: the app cleans its address bar (the key) while its own modules load, and the
// query goes with it. Import this module before them (main.tsx, dash.tsx).
const query = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('sky');
const ASKED: SkyPhase | null = PHASES.includes(query as SkyPhase) ? (query as SkyPhase) : null;

// The Appearance choice (prefs.ts calls setSkyChoice): a sky held all day, and a city the sun is measured from. Neither set: the clock, and the zone's main city.
let pinned: SkyPhase | null = null;
let chosenPlace: [number, number] | undefined;
let refresh = () => {};
/** Hold one sky (dawn, day, dusk or night; anything else follows the clock) and measure the sun from a city id ('' or an unknown id: the time zone's main city). */
export function setSkyChoice(pin: string, city: string): void {
  pinned = PHASES.includes(pin as SkyPhase) ? (pin as SkyPhase) : null;
  chosenPlace = cityPlace(city);
  refresh();
}

const dominant =(w: SkyWeights): SkyPhase => PHASES.reduce((a, b) => (w[b] > w[a] ? b : a));

// ---- the page: layers, tokens and the native caption (browser only) ----

type Bridge = { pywebview?: { api?: { sky?: (phase: string, paint: string, delay?: number, ms?: number) => unknown } } };
const RECHECK_MS = 5 * 60_000;

let told = ''; // the phase the window was last told
let stage = false; // a dark stage (the Brain's map) fills the page: the caption is night over it, whatever the sky
let timed: { delay: number; ms: number; at: number } | null = null; // the theme change on its way (captionFade), for the next tell only
const tell = () => {
  const sendNow = (window as Bridge).pywebview?.api?.sky;
  const fade = timed && performance.now() - timed.at < 1000 ? timed : null;
  timed = null;
  if (!sendNow || !told) return;
  const paint = stage ? 'night' : told;
  try {
    Promise.resolve(fade ? sendNow(told, paint, fade.delay, fade.ms) : sendNow(told, paint)).catch(() => {}); // a bridge that throws must never break the page
  } catch {
    /* no bridge */
  }
};

/** The theme is about to change on screen (theme.ts): the caption's change starts `delay` ms from now and takes `ms` (captionTiming in the motion module), so the
 *  native title bar fades with the page under it instead of jumping ahead of it. Kept for a second, or until the theme change ends (null clears it): a theme
 *  change that leaves the phase alone tells nothing, and a later tell must not take a stale wash delay. */
export function captionFade(when: [number, number] | null): void {
  timed = when && { delay: when[0], ms: when[1], at: performance.now() };
}

/** The page shows a dark stage (true) or its sky (false): the window's caption follows, so a light sky's title bar never sits over a dark stage. */
export function stageCaption(dark: boolean): void {
  if (dark === stage) return;
  stage = dark;
  tell();
}

/** What the page shows. A chosen theme is the user's word and wins: Dark is night, Light never goes dark: after sunset it is dusk's light lavender. Otherwise `?sky=` (screenshots, tests), else the sun. */
export function shown(now: Date, asked: SkyPhase | null, place?: [number, number]): SkyWeights {
  const only = (p: SkyPhase): SkyWeights => ({ dawn: 0, day: 0, dusk: 0, night: 0, [p]: 1 });
  const chosen = document.documentElement.dataset.theme;
  if (chosen === 'dark') return only('night');
  if (asked && !(chosen === 'light' && asked === 'night')) return only(asked);
  const sun = skyWeights(now, place);
  return chosen === 'light' && sun.night > 0 ? only('dusk') : sun;
}

/** Build the four sky layers once, keep them and the html tokens current, and tell the window its phase. Call once. */
export function startSky(): void {
  const html = document.documentElement;
  const sky = document.createElement('div');
  sky.className = 'sky';
  sky.setAttribute('aria-hidden', 'true');
  for (const p of PHASES) sky.append(Object.assign(document.createElement('i'), { className: `sky-l sky-${p}` }));
  document.body.prepend(sky);

  const update = () => {
    const w = shown(new Date(), ASKED ?? pinned, chosenPlace);
    const phase = dominant(w);
    const opacity = layerOpacities(w);
    for (const p of PHASES) html.style.setProperty(`--sky-${p}`, opacity[p].toFixed(3));
    html.dataset.sky = phase;
    if (phase !== told) {
      told = phase;
      tell();
    }
  };
  refresh = update;
  update();
  addEventListener('pywebviewready', tell); // the bridge may come after the first phase
  new MutationObserver(update).observe(html, { attributes: true, attributeFilter: ['data-theme'] });

  let timer = 0;
  const sync = () => {
    clearInterval(timer);
    if (document.hidden) return;
    update(); // a long hidden stretch: catch up at once
    timer = window.setInterval(update, RECHECK_MS);
  };
  document.addEventListener('visibilitychange', sync);
  sync();
}
