import { createStore } from '../../store';
import { REDUCE } from '../../hooks';
import type { BrainData } from './data';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The 3D engine's door. The engine (src/keepfold/assets/brain3d.js, bundled into dash.js) sets window.KeepfoldBrain and runs
// its own render loop inside one div that Stage3D renders empty; nothing in React draws a frame of it. This file only says
// whether it can run here and what colours it is given.
export const engine = (): any => (window as any).KeepfoldBrain;

/** What the engine draws with: the stage is the night look's deep-blue ground (its edge colour here; the engine fades a lighter blue in at the middle), the page text is the app's cream, the states are steps of lightness.
 *  The topics' own colours come from the layout (each on one of the eight data slots). */
export const COLORS = {
  stage: '#070B16', node: '#f6f2ea', label: '#f6f2ea', grow: '#ff7a57', read: '#ff7a57', grey: '#5e584e',
  state: { solid: '#f6f2ea', learning: '#b9b1a1', needs_refresh: '#8f8676' },
};

/** The mount threw once (a lost context at start, a broken blob): the map shows from then on, until the page is loaded again. */
export const h3 = createStore({ failed: false });

let gl2: boolean | null = null;
/** WebGL2 here? Asked once: a canvas that cannot give one has no galaxy and no night look, so the map stands in. */
const webgl2 = (): boolean => (gl2 ??= !!document.createElement('canvas').getContext('webgl2'));

/** Can this page draw the 3D views: a layout to draw, the engine, WebGL2, and motion allowed (the map is the calm way). */
export const can3d = (D: BrainData, failed: boolean): boolean =>
  !failed && !!D.m.blob && typeof engine()?.mount === 'function' && webgl2() && !matchMedia(REDUCE).matches;
