// Glass Tier 2: SVG refraction on floating chrome. Chromium is the only engine that takes an SVG filter in
// backdrop-filter, and that cannot be feature-tested (CSS.supports says yes elsewhere too), so one check of the
// engine decides: it puts the filter in the page and sets html.glass-t2 and --kf-glass (tokens.css puts them in front of the Tier 2 blur, --glass-blur-2).
// Everything else keeps Tier 1, a plain blur: the surface is a frosted panel, never an empty frame. The map is inline (data: URI, the dashboard CSP has no 'self'): red
// steers x and green steers y, neutral (grey 128) in the middle and leaning inward at the edges, so only the rim
// bends the backdrop.
// shortcut: the rim band is a share of the box, so a tall rail has a wider band than a toast; fix with per-class maps if it shows.
// One channel's gradient as an image: `hex` maps the level to the colour (red for x, green for y).
const channel = (vector: string, hex: (v: string) => string) => {
  const stops = [['0', 'ff'], ['.1', '80'], ['.9', '80'], ['1', '00']]
    .map(([o, v]) => `<stop offset='${o}' stop-color='${hex(v)}'/>`)
    .join('');
  const svg =
    `<svg xmlns='http://www.w3.org/2000/svg' width='100' height='100' viewBox='0 0 100 100' preserveAspectRatio='none'>` +
    `<defs><linearGradient id='g' ${vector}>${stops}</linearGradient></defs><rect width='100' height='100' fill='url(#g)'/></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
};

export function initGlass(): void {
  const data = (navigator as Navigator & { userAgentData?: { brands: { brand: string }[] } }).userAgentData;
  const chromium = data ? data.brands.some((b) => b.brand === 'Chromium') : navigator.userAgent.includes('Chrome/'); // no regex literal here: a "//" in the built code reads as a URL to the snapshot's scan
  if (!chromium) return;
  const ns = 'http://www.w3.org/2000/svg';
  const el = (name: string, attrs: Record<string, string>) => {
    const e = document.createElementNS(ns, name);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  };
  const svg = el('svg', { class: 'kf-defs', width: '0', height: '0', 'aria-hidden': 'true', focusable: 'false' });
  const filter = el('filter', { id: 'kf-glass', x: '0', y: '0', width: '100%', height: '100%', 'color-interpolation-filters': 'sRGB' });
  const image = (href: string, result: string) =>
    el('feImage', { href, x: '0', y: '0', width: '100%', height: '100%', preserveAspectRatio: 'none', result });
  filter.append(
    image(channel("x1='0' y1='0' x2='1' y2='0'", (v) => `#${v}0000`), 'mx'),
    image(channel("x1='0' y1='0' x2='0' y2='1'", (v) => `#00${v}00`), 'my'),
    el('feComposite', { in: 'mx', in2: 'my', operator: 'arithmetic', k1: '0', k2: '1', k3: '1', k4: '0', result: 'map' }), // red and green side by side
    el('feDisplacementMap', { in: 'SourceGraphic', in2: 'map', scale: '18', xChannelSelector: 'R', yChannelSelector: 'G' }),
  );
  svg.append(filter);
  document.body.append(svg);
  document.documentElement.style.setProperty('--kf-glass', 'url(#kf-glass)');
  document.documentElement.classList.add('glass-t2');
}
