import { createStore } from '../../store';
import type { BrainData } from './data';
import { brainLook, lookStyle } from './look';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The 3D engine's door. The engine (src/keepfold/assets/brain3d.js, bundled into dash.js) sets window.KeepfoldBrain and runs
// its own render loop inside one div that Stage3D renders empty; nothing in React draws a frame of it. This file only says
// whether it can run here, what colours it is given, and which look it draws in (look.ts: the shape, the colour theme, the labels, the websites).
const raw = (): any => (window as any).KeepfoldBrain;

let from: any = null, wrapped: any = null;
/** The engine, with the Brain's look in every mount it makes and kept current while the mount lives. */
export const engine = (): any => {
  const e = raw();
  if (!e || typeof e.mount !== 'function') return e;
  if (from !== e) {
    from = e;
    wrapped = {
      ...e,
      mount(el: HTMLElement, o: any) {
        const c = e.mount(el, { spin: brainLook.get().spin, ...o, style: { ...lookStyle(brainLook.get()), ...o?.style } });
        let spun = brainLook.get().spin;
        const off = brainLook.sub(() => {
          const l = brainLook.get();
          c.setStyle(lookStyle(l));
          if (l.spin !== spun) c.setSpin(spun = l.spin); // only when it changed: setSpin turns the brain at once
        });
        const end = c.destroy;
        c.destroy = (...a: unknown[]) => { off(); return end.apply(c, a); };
        return c;
      },
    };
  }
  return wrapped;
};

/** What the engine draws with: the stage is the night look's deep-blue ground (its edge colour here; the engine fades a lighter blue in at the middle), the page text is the app's cream, the states are steps of lightness.
 *  The topics' own colours come from the layout (each on one of the eight data slots); the colour theme (look.ts) recolours them. */
export const COLORS = {
  stage: '#070B16', node: '#f6f2ea', label: '#f6f2ea', grow: '#ff7a57', read: '#ff7a57', grey: '#5e584e',
  state: { solid: '#f6f2ea', learning: '#b9b1a1', needs_refresh: '#8f8676' },
};

/** The mount threw once (a lost context at start, a broken blob): the map shows from then on, until the page is loaded again. */
export const h3 = createStore({ failed: false });

let gl2: boolean | null = null;
/** WebGL2 here? A canvas that cannot give one has no galaxy and no night look, so the map stands in.
 *  Making a context wakes the GPU process (400 ms cold), so Home only asks if the browser has WebGL2 at all; the real probe runs once, when the Brain is shown. */
const webgl2 = (probe: boolean): boolean => {
  if (gl2 !== null) return gl2;
  if (!('WebGL2RenderingContext' in window)) return (gl2 = false);
  return probe ? (gl2 = !!document.createElement('canvas').getContext('webgl2')) : true;
};

/** Can this page draw the 3D views: a layout to draw, the engine and WebGL2. Reduced motion still gets them: the engine then makes no flight and swaps views with a fade.
 *  `probe`: the Brain is the page shown, so ask the GPU for real. */
export const can3d = (D: BrainData, failed: boolean, probe = false): boolean =>
  !failed && !!D.m.blob && typeof engine()?.mount === 'function' && webgl2(probe);
