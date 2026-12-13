/* The phone tab bar (under 900 px): five slots on the ink frame: Today, Chat, the capture slot in the middle, Review and More.
   It is the page's one "Sections" landmark on the phone (the rail is the landmark from 900 px). Today, Chat and Review are
   sections (their names here are the short ones; the More sheet holds every section under its full name); the capture slot
   opens Quick capture in the Keepfold app window; More opens the sheet. */
import { Ellipsis } from 'lucide-react';
import MoreSheet, { moreUi } from './MoreSheet';
import { post } from './actions';
import { toast } from './feedback';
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
      {needs && <span className="visually-hidden">, {review} waiting</span>}
    </a>
  );
}

// the desktop app owns the quick capture box (the hotkey's window); a browser tab has none, so say so
async function capture() {
  const r = await post<{ shown?: boolean }>('/api/window/capture');
  if (r && !r.shown) toast('Quick capture opens in the Keepfold app window.');
}

export default function TabBar() {
  const more = useStore(moreUi).open;
  return (
    <>
      <nav className="tabbar" aria-label="Sections">
        <Tab id="tonight" label="Today" />
        <Tab id="chat" label="Chat" />
        <button type="button" className="tab tab-capture" onClick={capture}>
          <span className="slot" aria-hidden="true" />
          Capture
        </button>
        <Tab id="review" label="Review" />
        <button type="button" className="tab" aria-haspopup="dialog" aria-expanded={more} onClick={() => moreUi.set({ open: true })}>
          <span className="tab-ico"><Ellipsis size={22} strokeWidth={1.75} aria-hidden="true" /></span>
          More
        </button>
      </nav>
      <MoreSheet />
    </>
  );
}
