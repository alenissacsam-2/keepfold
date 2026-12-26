import { useEffect, useLayoutEffect, useRef } from 'react';
import { useHtmlFlag } from '../../hooks';
import { t } from '../../i18n';
import { useStore } from '../../store';
import { useLayer } from '../layers';
import { LIVE } from '../mode';
import { route } from '../route';
import { where } from '../../shell/nav';
import { dash } from '../store';
import { brainLook } from './look';
import { stageCaption } from '../../solar';
import HomeDock from '../home/HomeDock';
import Bar from './Bar';
import { dataOf, type BrainData } from './data';
import Drawer from './Drawer';
import { drawField } from './engine';
import Legend from './Legend';
import Pull from './Pull';
import Rails from './Rails';
import { can3d, h3 } from './host';
import List from './List';
import Map2D from './Map2D';
import { prefetchMesh } from './mesh';
import Stage3D from './Stage3D';
import { bk, is3d, leaveFull, unpick, viewOf } from './store';

// The Brain page: a night stage under the sidebar (the 3D brain or galaxy, the List, or the map where there is no 3D), the title and filter on top, a card at the right
// for what is picked, and the ask bar at the bottom. Nothing here is a footer of its own: the sidebar's is the only one.

// The star field behind everything: drawn once for a size
function Field() {
  const cv = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const el = cv.current!, draw = () => drawField(el, el.clientWidth, el.clientHeight, getComputedStyle(el).getPropertyValue('--bk-text').trim() || '#fff');
    const ro = new ResizeObserver(() => { if (el.clientWidth > 0) draw(); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return <canvas ref={cv} className="bk-field" aria-hidden="true" />;
}

// Home's ask bar, answering over the stage; with a cluster picked, the question and the placeholder name it.
function BrainDock({ D }: { D: BrainData }) {
  const { sel } = useStore(bk);
  const c = sel ? (sel.kind === 'cluster' ? D.clusterAt.get(sel.id) : D.L.cl[D.at.get(sel.id) ?? -1]) : undefined;
  const name = c !== undefined && c >= 0 ? D.L.clusters[c].title : '';
  return (
    <HomeDock
      placeholder={name ? t('Ask or keep in {cluster}…', { cluster: name }) : t('Ask or keep anything…')}
      frame={name ? (text) => t('In {cluster}: {text}', { cluster: name, text }) : undefined}
    />
  );
}

export default function Brain() {
  const { home } = useStore(dash);
  const s = useStore(bk);
  const { failed } = useStore(h3);
  const here = useStore(where).g === 'dash', onBrain = useStore(route).current === 'brain' && here; // not while the app group is on screen
  const started = useRef(false); // the engine is made the first time the page is shown, never while Home is: it is the heavy part
  if (onBrain) started.current = true;
  useLayer(!!s.sel && onBrain, unpick);
  const D = home ? dataOf(home) : null, can = !!D && can3d(D, failed, onBrain);
  useLayoutEffect(() => { if (s.can3d !== can) bk.set({ can3d: can }); }, [can, s.can3d]);
  const meshRef = D?.m.blob && !D.m.blob.mesh ? (D.m.blob.mesh_ref as string | undefined) : undefined;
  useEffect(() => (can ? prefetchMesh(meshRef) : undefined), [can, meshRef]); // idle: the mesh is in the browser before Brain is opened
  const view = viewOf({ view: s.view, can3d: can }), three = is3d({ view: s.view, can3d: can }), full = s.full && three && onBrain;
  useLayer(full, leaveFull); // Esc leaves the full view (a picked card closes first: it was opened first)
  useEffect(() => { if (s.full && !full) leaveFull(); }, [s.full, full]); // another page, the List or the map: no full view
  // (the Map is keyed by it below: a new ground reads its colours again)
  const vellum = useStore(brainLook).ground === 'vellum' && view === 'map'; // the light ground is the Map's only: the 3D light is additive, and the List is a day page already
  const dark = onBrain && !!D && view !== 'list' && !vellum; // the 3D stage and the 2D map are dark in either theme, unless the map takes the vellum
  // what dash/brain.css and shell.css select on: html[data-stage-dark], [data-on-brain], [data-brain-list] and [data-fullview] (not :root:has, which is re-checked on every DOM change)
  useHtmlFlag('stage-dark', dark);
  useHtmlFlag('on-brain', onBrain);
  useHtmlFlag('brain-list', !!D && view === 'list'); // while the Brain is mounted, on any page: the List's own layout rules
  useHtmlFlag('fullview', full);
  useEffect(() => { stageCaption(dark); return () => stageCaption(false); }, [dark]);
  useEffect(() => { // the sidebar and tab bar sit behind the full stage: Tab must not reach them
    const chrome = full ? [...document.querySelectorAll<HTMLElement>('.ks-chrome')] : []; // the rail, and the tab bar after the page (Shell.tsx)
    if (!chrome.length) return;
    const was = chrome.map((c) => c.inert);
    chrome.forEach((c) => { c.inert = true; });
    return () => chrome.forEach((c, i) => { c.inert = was[i]; });
  }, [full]);
  if (!D) return null;
  return (
    <>
      <div className="bk stage" id="brain-stage" data-view={view} data-vellum={vellum ? '' : undefined} data-picked={s.sel ? '' : undefined} data-full={full ? '' : undefined}>
        {!three && <Field />}
        <Bar D={D} />
        {can && started.current && <Stage3D D={D} hidden={!three} />}
        {view === 'map' && <Map2D key={String(vellum)} D={D} />}
        {view === 'list' && <List D={D} />}
        <Drawer D={D} />
        {view !== 'list' && <Legend D={D} view={view} />}
        {three && !full && <Pull D={D} />}
        {view !== 'list' && <Rails D={D} />}
      </div>
      {LIVE && onBrain && !full && <BrainDock D={D} />}
    </>
  );
}
