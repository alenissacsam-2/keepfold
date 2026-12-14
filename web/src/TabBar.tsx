/* The phone tab bar (under 900 px): five slots on the ink frame: Today, Chat, the capture slot in the middle, Review and More.
   It is the page's one "Sections" landmark on the phone (the rail is the landmark from 900 px). Today, Chat and Review are
   sections (their names here are the short ones; the More sheet holds every section under its full name); the capture slot
   opens Quick capture in the Keepfold app window; More opens the sheet. */
import { t } from './i18n';
import { Ellipsis } from 'lucide-react';
import type { CSSProperties } from 'react';
import MoreSheet, { moreUi } from './MoreSheet';
import { capture } from './palette';
import { app } from './state';
import { route, show } from './route';
import { META, type SectionId } from './sections';
import { useStore } from './store';
import './tabbar.css';

function Tab({ id, label }: { id: SectionId; label: string }) {
  const cur = useStore(route).current;
  const { review } = useStore(app);
  const Icon = META[id].icon;
  const needs = id === 'review' && review > 0;
  return (
    <a
      className="tab"
      href={'#' + id}
      aria-current={cur === id ? 'page' : undefined}
      onClick={(e) => {
        e.preventDefault();
        show(id, true);
      }}
    >
      <span className="tab-ico">
        <Icon size={22} strokeWidth={1.75} aria-hidden="true" />
        {needs && <span className="tab-n" aria-hidden="true">{review}</span>}
      </span>
      {label}
      {needs && <span className="visually-hidden">{t(', {n} waiting', { n: review })}</span>}
    </a>
  );
}

export default function TabBar() {
  const more = useStore(moreUi).open;
  const cur = useStore(route).current;
  // the shared indicator sits over the current tab (none when the section is one only More lists); tabbar.css slides it on a pointer
  const at = cur === 'tonight' ? 0 : cur === 'chat' ? 1 : cur === 'review' ? 3 : -1;
  return (
    <>
      <nav className="tabbar" aria-label={t('Sections')} data-i={at} style={{ '--i': at } as CSSProperties}>
        <Tab id="tonight" label={t('Today')} />
        <Tab id="chat" label={t('Chat')} />
        <button type="button" className="tab tab-capture" onClick={capture}>
          <span className="slot" aria-hidden="true" />
          {t('Capture')}
        </button>
        <Tab id="review" label={t('Review')} />
        <button type="button" className="tab" aria-haspopup="dialog" aria-expanded={more} onClick={() => moreUi.set({ open: true })}>
          <span className="tab-ico"><Ellipsis size={22} strokeWidth={1.75} aria-hidden="true" /></span>
          {t('More')}
        </button>
      </nav>
      <MoreSheet />
    </>
  );
}
