import { t } from './i18n';
import { useLayoutEffect, useRef, type FocusEvent } from 'react';
import { Icon } from './kit';
import { Button, Panel } from './settings/ui';
import { embedded } from './api';
import { SCREENS } from './screens';
import { SKELETONS } from './skeletons';
import PageSkeleton from './settings/Skeleton';
import { useSection } from './lifecycle';
import { ArrowLeft } from 'lucide-react';
import { show } from './route';
import { SETTINGS, isSub, type SectionId } from './sections';

// where keyboard focus was inside the body: by id, a radio by name=value, else aria-label or text, and
// which of the same-named controls (app.js focusKey and put())
const focusKey = (e: Element) => (e.id ? '#' + e.id : e.getAttribute('name') ? `${e.getAttribute('name')}=${(e as HTMLInputElement).value}`
  : e.getAttribute('aria-label') || e.textContent || '');
type Spot = { tag: string; key: string; n: number };

// the first answer: two cards shaped like the final layout (a heading line, three rows of a name and a sentence), r3d.css
const Loading = () => (
  <>
    {[0, 1].map((i) => (
      <div key={i} className="sheet ph" aria-hidden="true">
        <span className="ph-head"><span className="ph-bar ph-short" /></span>
        {[0, 1, 2].map((r) => (
          <span key={r} className="ph-row"><span className="ph-bar ph-short" /><span className="ph-bar ph-long" /></span>
        ))}
      </div>
    ))}
  </>
);

// The body of one page: the page's screen (screens.ts) under the one lifecycle (lifecycle.ts). The h1 and the lede are the
// shell's page head (App.tsx); a page with no server (embedded) draws no body, as a screen would ask the app for one.
export default function Section({ id }: { id: SectionId }) {
  const box = useRef<HTMLDivElement>(null);
  const spot = useRef<Spot | null>(null);
  const screen = SCREENS[id];
  const snap = !!embedded();
  const { entry, reload } = useSection(id, !snap);
  // a redraw that dropped the focused control puts focus on its twin, else on the h1
  useLayoutEffect(() => {
    const b = box.current, s = spot.current;
    if (!b || !s || document.activeElement !== document.body) return;
    const found = [...b.querySelectorAll(s.tag)].filter((e) => focusKey(e) === s.key);
    ((found[s.n] ?? found[0] ?? document.querySelector('main h1')) as HTMLElement | null)?.focus({ preventScroll: true });
  }, [entry.data]);
  const keep = (e: FocusEvent<HTMLDivElement>) => {
    const a = e.target as HTMLElement;
    const k = focusKey(a);
    spot.current = { tag: a.tagName, key: k, n: [...e.currentTarget.querySelectorAll(a.tagName)].filter((x) => focusKey(x) === k).indexOf(a) };
  };
  let body;
  if (snap) {
    body = null;
  } else if (entry.error) {
    body = (
      <Panel title={t('Not available')} action={<Button onClick={reload}>{t('Try again')}</Button>}>
        <p className="pad">{entry.error}</p>
      </Panel>
    );
  } else {
    body = (
      <div
        ref={box}
        className={'body' + (entry.busy && entry.has ? ' refreshing' : '')}
        aria-busy={entry.busy}
        data-state={entry.has ? 'ready' : 'loading'}
        onFocusCapture={keep}
        onBlurCapture={(e) => {
          if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) spot.current = null;
        }}
      >
        {entry.has ? screen(entry.data) : isSub(id) ? <PageSkeleton /> : (SKELETONS[id] ?? <Loading />)}
      </div>
    );
  }
  return (
    <section id={`s-${id}`}>
      {isSub(id) && (
        <a className="sh-back" href="#settings" onClick={(e) => { if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return; e.preventDefault(); show('settings', true); }}>
          <Icon icon={ArrowLeft} size={16} />{SETTINGS.title}
        </a>
      )}
      {body}
    </section>
  );
}
