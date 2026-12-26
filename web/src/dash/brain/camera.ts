// The map's camera, as pure functions (no DOM, no i18n: node tests import this file directly).
// A camera maps a world point to the screen: screen = world * k + (x, y). The fit is the camera that puts the whole
// box in the HUD's safe area; the zoom level names what the map shows at a zoom relative to that fit.
export type Box = [number, number, number, number]; // x0, y0, x1, y1
export type Cam = { k: number; x: number; y: number };
export type Safe = { top: number; right: number; bottom: number; left: number };

const GAP = 16;
export const ZOOM_MIN = 0.5, ZOOM_MAX = 8; // relative to the fit

/** The part of the canvas no chrome covers: the top bar and 16 px, the drawer (when open) and 16 px, the ask bar and 16 px, 16 px on the left.
 *  `sheet` is a bottom sheet's height (a phone's drawer), added under the ask bar. */
export function safeArea(o: { bar: number; dock: number; drawer: number; open: boolean; sheet?: number }): Safe {
  return { top: o.bar + GAP, right: o.open ? o.drawer + GAP : GAP, bottom: o.dock + (o.sheet ?? 0) + GAP, left: GAP };
}

/** The camera that fits `box` into the safe area of a W x H canvas, centred in what is left. `maxK` caps the scale (one lone point must not fill the screen). */
export function fitBounds(box: Box, W: number, H: number, s: Safe, maxK = Infinity): Cam {
  const w = Math.max(1, W - s.left - s.right), h = Math.max(1, H - s.top - s.bottom);
  const bw = Math.max(1e-6, box[2] - box[0]), bh = Math.max(1e-6, box[3] - box[1]);
  const k = Math.min(w / bw, h / bh, maxK);
  return { k, x: s.left + w / 2 - ((box[0] + box[2]) / 2) * k, y: s.top + h / 2 - ((box[1] + box[3]) / 2) * k };
}

/** The camera after zooming to `to` (absolute scale, clamped to 0.5x to 8x of the fit) with the screen point (px, py) held still. */
export function zoomAbout(c: Cam, fitK: number, px: number, py: number, to: number): Cam {
  const k = Math.min(fitK * ZOOM_MAX, Math.max(fitK * ZOOM_MIN, to)), r = k / c.k;
  return { k, x: px - (px - c.x) * r, y: py - (py - c.y) * r };
}

export type Level = 'halo' | 'field' | 'ego';
/** What the map shows at zoom `z` (the camera's scale over the fit's): below .55 the clusters' halos, to 1.25 the field of memories, above it the ego lens around the focused item. */
export const zoomLevel = (z: number): Level => (z < 0.55 ? 'halo' : z <= 1.25 ? 'field' : 'ego');

export type Label = { id: string; x: number; y: number; w: number; h: number; pri: number };
/** At most `max` labels, the highest priority first, none overlapping a label already placed (x, y is the label's top left). */
export function labelBudget(labels: Label[], max = 50): Label[] {
  const out: Label[] = [];
  for (const l of [...labels].sort((a, b) => b.pri - a.pri)) {
    if (out.length >= max) break;
    if (out.some((o) => l.x < o.x + o.w && l.x + l.w > o.x && l.y < o.y + o.h && l.y + l.h > o.y)) continue;
    out.push(l);
  }
  return out;
}

/** What the 3D engine frames the brain and the galaxy inside, and where its labels stop: below the title and tools (112 px), above the ask bar (92 px: the bar and its
 *  20 px lift, plus air; labels also keep out of the bar's strip of that height), clear of the dock (88 px). The full view has no header or bar: a margin all round.
 *  A phone's stage is already cut to the free part of the screen (brain.css), so it keeps no margin of its own.
 *  `edge` is how far the open chrome reaches into the stage from its left and right sides, in px (the rails' right edge, the card's or the key's width; Stage3D.tsx): the brain is
 *  framed beside it with GAP to spare, never under it. The dock's 88 px is the least the right side keeps. */
export function stageSafe(width: number, full: boolean, edge = { left: 0, right: 0 }): Safe {
  if (!full && width < 768) return { top: 0, right: 0, bottom: 0, left: 0 };
  const beside = (px: number) => (px > 0 ? px + GAP : 0);
  return { top: full ? 24 : 112, right: Math.max(88, beside(edge.right)), bottom: full ? 24 : 92, left: beside(edge.left) };
}
