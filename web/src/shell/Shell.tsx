import { useState, type ReactNode } from 'react';
import { useMedia } from '../hooks';
import PhoneTabs from './PhoneTabs';
import { SearchContext } from './search';
import Sidebar from './Sidebar';
import type { Edition, Entry, NavId } from './nav';

// The rail's fold is remembered; until the learner chooses, a wide window is open and a narrow one is folded.
const FOLD = 'keepfold-rail';
const readFold = (): 'open' | 'folded' | null => {
  try {
    const v = localStorage.getItem(FOLD);
    return v === 'open' || v === 'folded' ? v : null;
  } catch {
    return null; /* storage off */
  }
};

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
export default function Shell({ here, edition, current, onNavigate, onSearch, live, review, head, notice, dock, sideSlot, sheetExtra, capture, busy, inert, after, children }: Props) {
  const wide = useMedia('(min-width: 1100px)');
  const [pref, setPref] = useState(readFold);
  const folded = pref ? pref === 'folded' : !wide;
  const fold = () => {
    const next = folded ? 'open' : 'folded';
    setPref(next);
    try {
      localStorage.setItem(FOLD, next);
    } catch {
      /* storage off */
    }
  };
  return (
    <SearchContext.Provider value={onSearch}>
    <div className="ks" data-folded={folded || undefined}>
      <div inert={inert} className="ks-chrome">
        <Sidebar here={here} edition={edition} current={current} folded={folded} onFold={fold} onSearch={onSearch} onNavigate={onNavigate} review={review} live={live} slot={sideSlot} />
        <PhoneTabs here={here} edition={edition} current={current} onNavigate={onNavigate} onSearch={onSearch} review={review} live={live} capture={capture} extra={sheetExtra} />
      </div>
      <main id="main" className="ks-main" aria-busy={busy || undefined}>
        <div className="ks-wrap">
          {notice}
          <div inert={inert}>
            {head}
            {children}
          </div>
          {after}
        </div>
      </main>
      {dock && <div inert={inert}>{dock}</div>}
    </div>
    </SearchContext.Provider>
  );
}
