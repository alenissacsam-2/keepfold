import { t } from './i18n';
import { useLayoutEffect, useRef, type FocusEvent } from 'react';
import { Handoff, Icon } from './kit';
import { Button, Panel } from './settings/ui';
import { embedded } from './api';
import { SCREENS } from './screens';
import { ChatSkeleton, QueueSkeleton, StatusSkeleton, WrapSkeleton } from './screens/skeleton';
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

// the first answer: tiles shaped like the page that comes (Needs you, the wrap-up, Chat and Status have their own shapes)
const SHAPE: Partial<Record<SectionId, () => React.JSX.Element>> = { review: QueueSkeleton, tonight: WrapSkeleton, chat: ChatSkeleton, status: StatusSkeleton };
const Loading = ({ id }: { id: SectionId }) => {
  const Shape = SHAPE[id] ?? PageSkeleton;
  return <Shape />;
};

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
        <Handoff key={id} ready={entry.has} skeleton={<Loading id={id} />}>{entry.has ? screen(entry.data) : null}</Handoff>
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
