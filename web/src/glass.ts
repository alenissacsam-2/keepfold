// Glass Tier 2: SVG refraction on floating chrome. Chromium is the only engine that takes an SVG filter in
// backdrop-filter, and that cannot be feature-tested (CSS.supports says yes elsewhere too), so one check of the
// engine decides: it puts the filter in the page and sets html.glass-t2 and --glass-t2 (glass.css turns them into --glass-blur).
// Everything else keeps Tier 1, a plain blur. The map is inline (data: URI, the dashboard CSP has no 'self'): red
// steers x and green steers y, neutral (grey 128) in the middle and leaning inward at the edges, so only the rim
// bends the backdrop.
// shortcut: the rim band is a share of the box, so a tall rail has a wider band than a toast; fix with per-class maps if it shows.
const channel = (id: string, vector: string, hex: (v: string) => string) =>
  `<linearGradient id='${id}' ${vector}>` +
  [['0', 'ff'], ['.1', '80'], ['.9', '80'], ['1', '00']].map(([o, v]) => `<stop offset='${o}' stop-color='${hex(v)}'/>`).join('') +
  `</linearGradient>`;

function refractionMap(): string {
  const svg =
    `<svg xmlns='http://www.w3.org/2000/svg' width='100' height='100' viewBox='0 0 100 100' preserveAspectRatio='none'>` +
    `<defs>${channel('r', "x1='0' y1='0' x2='1' y2='0'", (v) => `#${v}0000`)}${channel('g', "x1='0' y1='0' x2='0' y2='1'", (v) => `#00${v}00`)}</defs>` +
    `<rect width='100' height='100' fill='#000'/>` +
    `<rect width='100' height='100' fill='url(#r)' style='mix-blend-mode:screen'/>` +
    `<rect width='100' height='100' fill='url(#g)' style='mix-blend-mode:screen'/></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

export function initGlass(): void {
  const data = (navigator as Navigator & { userAgentData?: { brands: { brand: string }[] } }).userAgentData;
  const chromium = data ? data.brands.some((b) => b.brand === 'Chromium') : navigator.userAgent.includes('Chrome/'); // no regex literal here: a "//" in the built code reads as a URL to the snapshot's scan
  if (!chromium) return;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'kf-defs');
  svg.setAttribute('width', '0');
  svg.setAttribute('height', '0');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.innerHTML =
    `<filter id="kf-glass" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">` +
    `<feImage href="${refractionMap()}" x="0" y="0" width="100%" height="100%" preserveAspectRatio="none" result="map"/>` +
    `<feDisplacementMap in="SourceGraphic" in2="map" scale="18" xChannelSelector="R" yChannelSelector="G"/></filter>`;
  document.body.append(svg);
  document.documentElement.style.setProperty('--glass-t2', 'url(#kf-glass) blur(12px) saturate(150%)');
  document.documentElement.classList.add('glass-t2');
}
