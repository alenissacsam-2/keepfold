import { LEG_PATHS, MARK_PATHS, W, WORD, WORD_X } from '../Logo';

/* "Your year in Keepfold": the share card, drawn on a canvas from counts only. The card is the year, four numbers and the 12-week grid's shapes: no title,
   topic, name or search term can reach it, because the endpoint (GET /api/share-card, an allow-list) has none to give. Every colour comes from the page's
   tokens, so the card follows the theme; the wordmark and the mark are the Logo's own paths, so the card needs no font for them. */

export type CardData = { year: number; kept: number; solid: number; days_active: number; reviews: number; grid: number[] };
/** The words the card draws (the page's language): the labels under the numbers. */
export type CardWords = { kept: string; solid: string; days: string; reviews: string };
export type Ink = { bg: string; tx: string; tx2: string; empty: string; heat: string[]; mk: Record<string, string>; dark: boolean; font: string };

export const W_PX = 1080, H_PX = 1350;
const PAD = 80, CELL = 60, GAP = 12, COLS = 12, ROWS = 7;
const EYES: [number, number][] = [[203, 176], [238, 166]]; // the box's two eyes at full size (Logo.tsx draws them in JSX)

const MARK = ['ink', 'face', 'flap', 'crease', 'red', 'eye'];

/** The page's colours now: tokens off the root, the mascot's off a probe `.logo` (mascot.css holds them). */
export function inkFromPage(): Ink {
  const root = getComputedStyle(document.documentElement);
  const get = (name: string) => root.getPropertyValue(name).trim();
  const probe = document.body.appendChild(document.createElement('span'));
  probe.className = 'logo';
  const lg = getComputedStyle(probe);
  const mk = Object.fromEntries(MARK.map((k) => [k, lg.getPropertyValue(`--mk-${k}`).trim()]));
  probe.remove();
  return {
    bg: get('--cardbg'), tx: get('--tx'), tx2: get('--tx-soft'), empty: get('--hair2'), heat: [get('--heat-1'), get('--heat-2'), get('--heat-3')],
    mk, dark: root.colorScheme.includes('dark'), font: get('--font-sans'),
  };
}

/** The lockup (mark, then the word) with its top-left at x, y and `s` px per mark unit. */
function drawLockup(ctx: CanvasRenderingContext2D, x: number, y: number, s: number, ink: Ink) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(s, s);
  ctx.translate(-124, -68); // the lockup's viewBox origin (Logo.tsx)
  const fill = (d: string, color: string) => {
    const p = new Path2D(d);
    ctx.fillStyle = color;
    ctx.fill(p);
    return p;
  };
  LEG_PATHS.forEach((d) => fill(d, ink.mk.ink));
  for (const [cls, d] of MARK_PATHS) {
    const p = fill(d, ink.mk[cls.slice('mk-fill-'.length)]);
    if (ink.dark && cls === 'mk-fill-ink') { // the ink body would vanish on a dark card: the crease tone outlines it (mascot.css)
      ctx.strokeStyle = ink.mk.crease;
      ctx.lineWidth = 1.5 / s;
      ctx.stroke(p);
    }
  }
  ctx.fillStyle = ink.mk.eye;
  for (const [cx, cy] of EYES) { ctx.beginPath(); ctx.arc(cx, cy, 5, 0, Math.PI * 2); ctx.fill(); }
  ctx.save();
  ctx.translate(WORD_X, 257.5);
  ctx.scale(W, W);
  fill(WORD, ink.tx);
  ctx.restore();
  ctx.restore();
}

/** The 12-week grid as squares, one column a week, top-left at x, y: levels 0 to 3, a week not yet lived is left blank. */
function drawGrid(ctx: CanvasRenderingContext2D, x: number, y: number, grid: number[], ink: Ink) {
  grid.forEach((level, i) => {
    ctx.fillStyle = level > 0 ? ink.heat[Math.min(level, 3) - 1] : ink.empty;
    ctx.beginPath();
    ctx.roundRect(x + Math.floor(i / ROWS) * (CELL + GAP), y + (i % ROWS) * (CELL + GAP), CELL, CELL, 12);
    ctx.fill();
  });
}

/** Every text the card draws, and where: the year, then each number with its label under it. Only these reach `fillText`. */
export function cardTexts(card: CardData, words: CardWords): { text: string; x: number; y: number; size: number; weight: number; tone: 'tx' | 'tx2' }[] {
  const nums: [number, string][] = [[card.kept, words.kept], [card.solid, words.solid], [card.days_active, words.days], [card.reviews, words.reviews]];
  const half = (W_PX - 2 * PAD) / 2;
  return [
    { text: String(card.year), x: PAD, y: 360, size: 150, weight: 700, tone: 'tx' },
    ...nums.flatMap(([n, label], i) => {
      const x = PAD + (i % 2) * half, y = 500 + Math.floor(i / 2) * 150;
      return [
        { text: String(n), x, y, size: 88, weight: 650, tone: 'tx' as const },
        { text: label, x, y: y + 42, size: 30, weight: 500, tone: 'tx2' as const },
      ];
    }),
  ];
}

/** Paints the whole card on a W_PX x H_PX canvas. The fonts must be loaded first (`loadFonts`). */
export function drawCard(ctx: CanvasRenderingContext2D, card: CardData, words: CardWords, ink: Ink) {
  ctx.fillStyle = ink.bg;
  ctx.fillRect(0, 0, W_PX, H_PX);
  drawLockup(ctx, PAD, PAD, 0.5, ink);
  ctx.textBaseline = 'alphabetic';
  for (const { text, x, y, size, weight, tone } of cardTexts(card, words)) {
    ctx.font = `${weight} ${size}px ${ink.font}`;
    ctx.fillStyle = ink[tone];
    ctx.fillText(text, x, y);
  }
  drawGrid(ctx, PAD, 780, card.grid, ink);
}

/** Waits for the faces the card's texts use (a face loads on first use, and a canvas does not wait for it). */
export async function loadFonts(card: CardData, words: CardWords, ink: Ink) {
  await Promise.all(cardTexts(card, words).map((x) => document.fonts.load(`${x.weight} ${x.size}px ${ink.font}`, x.text)));
}
