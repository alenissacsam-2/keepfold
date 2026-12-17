import { ChevronRight } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useStore } from '../../store';
import { t, tn } from '../../i18n';
import { regionColor } from '../home/model';
import { dash } from '../store';
import { bs, choose, chooseSite, focusLobe } from './host';
import { modelOf, recentPagesOf, REGIONS, regionOf, topPagesOf } from './model';

// The outline: topic > page as a WAI tree, an equal route to the canvas (X6b). Roving tabindex; Up, Down, Home,
// End, Right, Left, Enter and Space (ignored with Ctrl, Meta or Alt). Pages are built on first open (the top 20 by
// links; in the Galaxy the 20 last touched, newest first). Open state is kept by key, so a live refill leaves open topics open.
type Node = { key: string; level: number; cls: string; label: string; aria: string; n: number; kids: Node[]; swatch?: string | null; selected?: boolean };

export default function Outline() {
  const { home } = useStore(dash);
  const { lobe, pick, engineView } = useStore(bs);
  const galaxy = engineView === 'galaxy';
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const built = useRef(new Set<string>());
  const [tab, setTab] = useState('');
  const ul = useRef<HTMLUListElement>(null);
  const m = home ? modelOf(home) : null;
  const tree = useMemo<Node[]>(() => {
    if (!m || !m.blob) return [];
    const lobes = m.blob.lobes.filter((l) => l.count > 0), out: Node[] = [];
    for (const [r, word] of REGIONS) {
      const ls = lobes.filter((l) => regionOf(l) === r);
      if (!ls.length) continue;
      out.push({ key: `region:${r}`, level: 1, cls: 'region', label: word, aria: '', n: ls.reduce((a, l) => a + l.count, 0), kids: ls.map((l) => ({
        key: l.id, level: 2, cls: 'lobe', label: l.title, aria: `${l.title}, ${tn(l.count, '{n} page', '{n} pages')}`, n: l.count, swatch: regionColor(m.home, l.id) ?? 'var(--color-ink-soft)',
        kids: (built.current.has(l.id) ? (galaxy ? recentPagesOf : topPagesOf)(m, l.id, 20) : []).map((p) => ({ key: p.id, level: 3, cls: 'page', label: p.title, aria: '', n: 0, kids: [] })),
      })) });
    }
    const st = m.blob.stem;
    if (st && st.shown && Array.isArray(st.sites)) {
      const visits = (x: any[]) => +x[2] || 0;
      out.push({ key: 'region:browsing', level: 1, cls: 'region', label: t('Browsing'), aria: '', n: st.shown, kids:
        st.sites.filter(Array.isArray).sort((a, b) => visits(b) - visits(a) || String(a[0]).localeCompare(String(b[0]))).slice(0, 20).map((x) => ({
          key: 'site:' + x[0], level: 2, cls: 'page site', label: String(x[0]), aria: `${x[0]}, ${t('website')}, ${tn(visits(x), '{n} visit', '{n} visits')}`, n: visits(x), kids: [] })) });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [m, open, galaxy]);
  const isOpen = (n: Node) => (n.key in open ? open[n.key] : n.cls === 'region' && n.key !== 'region:browsing');
  const expandable = (n: Node) => n.cls === 'region' || n.cls === 'lobe';
  // the visible items in order, for the keys
  const vis: { n: Node; parent: Node | null }[] = [];
  const walk = (ns: Node[], parent: Node | null) => { for (const n of ns) { vis.push({ n, parent }); if (expandable(n) && isOpen(n)) walk(n.kids, n); } };
  walk(tree, null);
  useEffect(() => { if (!vis.some((v) => v.n.key === tab) && vis[0]) setTab(vis[0].n.key); });
  const focusKey = useRef<string | null>(null);
  useEffect(() => {
    if (focusKey.current) { ul.current?.querySelector<HTMLElement>(`[data-k="${CSS.escape(focusKey.current)}"]`)?.focus(); focusKey.current = null; }
  });
  const set = (n: Node, on: boolean) => {
    if (n.cls === 'lobe') built.current.add(n.key);
    setOpen((o) => ({ ...o, [n.key]: on }));
  };
  const go = (key: string | undefined) => { if (key) { setTab(key); focusKey.current = key; } };
  const activate = (n: Node) => {
    if (n.cls === 'region') set(n, !isOpen(n));
    else if (n.cls === 'lobe') { set(n, true); focusLobe(n.key); }
    else if (n.cls.includes('site')) chooseSite(n.key);
    else choose(n.key);
  };
  const keydown = (e: KeyboardEvent<HTMLUListElement>) => {
    const li = (e.target as HTMLElement).closest<HTMLElement>('[role="treeitem"]');
    if (!li || e.ctrlKey || e.metaKey || e.altKey) return;
    const i = vis.findIndex((v) => v.n.key === li.dataset.k);
    if (i < 0) return;
    const { n, parent } = vis[i];
    if (e.key === 'ArrowDown') go(vis[i + 1]?.n.key);
    else if (e.key === 'ArrowUp') go(vis[i - 1]?.n.key);
    else if (e.key === 'Home') go(vis[0].n.key);
    else if (e.key === 'End') go(vis[vis.length - 1].n.key);
    else if (e.key === 'ArrowRight') {
      if (expandable(n) && !isOpen(n)) set(n, true);
      else if (expandable(n) && isOpen(n)) go(n.kids[0]?.key);
    } else if (e.key === 'ArrowLeft') {
      if (expandable(n) && isOpen(n)) set(n, false);
      else go(parent?.key);
    } else if (e.key === 'Enter' || e.key === ' ') activate(n);
    else return;
    e.preventDefault();
  };
  const item = (n: Node) => {
    const exp = expandable(n), on = exp && isOpen(n);
    const sel = n.cls === 'lobe' ? lobe === n.key : n.cls === 'page' ? pick?.id === n.key : n.cls.includes('site') ? pick?.id === n.key : undefined;
    return (
      <li key={n.key} role="treeitem" className={n.cls} data-k={n.key} aria-level={n.level} aria-expanded={exp ? on : undefined} aria-selected={sel}
        aria-label={n.aria || undefined} tabIndex={n.key === tab ? 0 : -1}
        onClick={(e) => { if ((e.target as HTMLElement).closest('li') !== e.currentTarget) return; setTab(n.key); (e.currentTarget as HTMLElement).focus(); activate(n); }}>
        <div className="ti">
          {exp ? <ChevronRight className="ti-chev" size={14} strokeWidth={1.75} aria-hidden="true" /> : <span className="ti-gap" aria-hidden="true" />}
          {n.swatch && <i className="ti-sw" aria-hidden="true" style={{ background: n.swatch }} />}
          <span className="nm">{n.label}</span>
          {n.n > 0 && <span className="n tabular">{n.n.toLocaleString('en')}</span>}
        </div>
        {exp && (n.cls === 'lobe' ? built.current.has(n.key) : true) ? <ul role="group" hidden={!on}>{n.kids.map(item)}</ul> : exp ? <ul role="group" hidden /> : null}
      </li>
    );
  };
  if (!m || !m.blob) return null;
  return (
    <div className="outline-box">
      <button type="button" className="chip" id="all-lobes" aria-pressed={!lobe} onClick={() => focusLobe(null)}>{t('All topics')}</button>
      <ul className="outline" id="outline" role="tree" aria-label={t('Outline')} ref={ul} onKeyDown={keydown}>{tree.map(item)}</ul>
      {!tree.length && <p className="hempty">{t('No topics yet. Pages you save gather into topics here.')}</p>}
    </div>
  );
}
