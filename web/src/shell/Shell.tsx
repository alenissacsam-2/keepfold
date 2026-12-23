import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { keyInput, swapView } from '../motion';
import { useMedia } from '../hooks';
import PhoneTabs from './PhoneTabs';
import { FOLD, readFold } from './fold';
import { HeadExtraContext, SearchContext } from './search';
import Sidebar from './Sidebar';
import { ITEMS, type Edition, type Entry, type NavId } from './nav';
import { foldView } from './swap';

type Props = {
  /** which entry this is: `/` is the dashboard, `/manage` the app */
  here: Entry;
  edition: Edition;
  /** the place the sidebar marks (null on a page with none) */
  current: NavId | null;
  onNavigate: (id: NavId) => void;
  onSearch: () => void;
  /** false in the static export: no server, so nothing the app owns is offered */
  live: boolean;
  review?: number;
  /** the PageHead; pages with several panels (the dashboard) put a PageHead in each panel instead */
  head?: ReactNode;
  /** a notice row above the page (the app is gone, the data is old) */
  notice?: ReactNode;
  /** drawn at the left of every page head's pill row (the dashboard's update chip) */
  headExtra?: ReactNode;
  /** the composer, or nothing */
  dock?: ReactNode;
  /** a slot under the sidebar's search row (the Business space picker) */
  sideSlot?: ReactNode;
  /** controls the phone's More sheet carries beside the sky toggle (the dashboard's private switch, which a phone's page head has no room for) */
  sheetExtra?: ReactNode;
  /** keeps a thought for the phone's + (POST /api/capture); absent in the static export */
  capture?: (text: string) => Promise<void>;
  busy?: boolean;
  /** the app is gone: the sidebar and the page are inert */
  inert?: boolean;
  /** after the page inside <main>, e.g. the job line and the live region */
  after?: ReactNode;
  children: ReactNode;
};

/** The one frame both entries wear: the sky (solar.ts, behind everything), the glass sidebar (a tab bar under 768 px),
 *  the main column with its page head, and the dock. Pages fill `children`. */
export default function Shell({ here, edition, current, onNavigate, onSearch, live, review, head, notice, headExtra, dock, sideSlot, sheetExtra, capture, busy, inert, after, children }: Props) {
  const wide = useMedia('(min-width: 1100px)');
  const [pref, setPref] = useState(readFold);
  const folded = pref ? pref === 'folded' : !wide;
  // a night stage (the Brain) puts the whole page in the night set, whichever sky or theme is on: the rail, the dock and the List
  // keep the stage's colours, so the page never flips to day when the view changes (tokens.css, data-page-night)
  const night = !!current && !!ITEMS[current].night;
  useLayoutEffect(() => {
    document.documentElement.toggleAttribute('data-page-night', night);
    return () => document.documentElement.removeAttribute('data-page-night');
  }, [night]);
  // A click on a place cross-fades the old page into the new one (a root view transition, --dur-page; a key press changes it at once). The new page
  // must not start from nothing: fading the column in alone (the way a change of place used to look) shows the empty sky for a frame or two
  // (opacity 0 over an already-hidden old page), and from a light page to the Brain's night stage that is a dark flash. Both pictures are whole for the whole fade here.
  const go = (id: NavId) => {
    if (keyInput() || document.hidden) return onNavigate(id);
    void swapView(() => flushSync(() => onNavigate(id)), 'screen');
  };
  // Any other change of place (Back, a link in the page) fades the column in (180 ms, 120 under reduced motion; a key press changes it at once).
  // Only opacity: a transform on the column would make it the containing block of the Brain's fixed stage for the length of the fade
  const wrap = useRef<HTMLDivElement>(null);
  const seen = useRef(current);
  useLayoutEffect(() => {
    if (seen.current === current) return;
    const arriving = seen.current === null; // the app picks its first place from the address after the first draw: that is the page arriving, not a change of place
    seen.current = current;
    if (arriving || document.documentElement.dataset.input === 'key' || document.documentElement.dataset.vt === 'screen') return; // the view transition is the fade
    const slow = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    wrap.current?.animate?.({ opacity: [0, 1] }, { duration: slow ? 180 : 120, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' });
  }, [current]);
  const fold = () => {
    const next = folded ? 'open' : 'folded';
    foldView(() => setPref(next));
    try {
      localStorage.setItem(FOLD, next);
    } catch {
      /* storage off */
    }
  };
  return (
    <SearchContext.Provider value={onSearch}>
    <HeadExtraContext.Provider value={headExtra}>
    <div className="ks" data-folded={folded || undefined}>
      <div inert={inert} className="ks-chrome">
        <Sidebar here={here} edition={edition} current={current} folded={folded} onFold={fold} onSearch={onSearch} onNavigate={go} review={review} live={live} slot={sideSlot} />
      </div>
      <main id="main" className="ks-main" aria-busy={busy || undefined}>
        <div ref={wrap} className="ks-wrap">
          {notice}
          <div inert={inert}>
            {head}
            {children}
          </div>
          {after}
        </div>
      </main>
      {dock && <div inert={inert}>{dock}</div>}
      {/* the tab bar is fixed at the bottom whatever its place in the markup: last, so a keyboard or a screen reader reaches the page before it */}
      <div inert={inert} className="ks-chrome">
        <PhoneTabs here={here} edition={edition} current={current} onNavigate={go} onSearch={onSearch} review={review} live={live} capture={capture} extra={sheetExtra} />
      </div>
    </div>
    </HeadExtraContext.Provider>
    </SearchContext.Provider>
  );
}
