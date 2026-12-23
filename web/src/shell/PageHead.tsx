import { useContext, type ReactNode } from 'react';
import { Icon, SearchGlyph } from '../kit';
import { useMedia } from '../hooks';
import { t } from '../i18n';
import { dateLine, useNow } from './phase';
import { PrivacyPill } from './Privacy';
import { HeadExtraContext, SearchContext } from './search';
import { LIVE } from '../dash/mode';

type Props = {
  /** the h1: a greeting on Home (see `greeting`), the page's name elsewhere */
  title: string;
  /** one line under the title; bold the counts with <b> */
  lead?: ReactNode;
  /** the h1's id (the skip link and the tab panel point at it) */
  id?: string;
  /** "Monday, 11:21 AM" above the title; off unless asked: Home alone shows it (R7) */
  date?: boolean;
  /** the privacy pill at the top right; the default is the shared PrivacyPill; null hides it */
  pill?: ReactNode;
  /** the Private lock, drawn beside the pill (on a phone it lives in the More sheet) */
  lock?: ReactNode;
  /** the mascot, Home only: called with its size (112 px on a desktop, 40 on a phone) */
  mascot?: (size: number) => ReactNode;
  /** something at the right of the title row (a page's scenario chips); under the title on a narrow screen */
  aside?: ReactNode;
  /** the big title (56 px) a page with one subject has, instead of the 36 px greeting */
  display?: boolean;
  /** a sub-page's BackLink, the head's first row */
  back?: ReactNode;
};

/** The top of a page: the date line (Home's alone; with no date line, the back link) and the privacy pill, then the title and its one line, the mascot at the right on Home. */
export default function PageHead({ title, lead, id, date = false, pill, lock, mascot, aside, display, back }: Props) {
  const now = useNow();
  const phone = useMedia('(max-width: 767.98px)');
  const onSearch = useContext(SearchContext);
  const extra = useContext(HeadExtraContext);
  // the dashboard's pill leads to the same dialog as the app's: a live page links to it, a snapshot (no app) just says it
  const showPill = pill === undefined ? <PrivacyPill href={LIVE ? '/manage#egress' : undefined} /> : pill;
  const backInTop = !!back && !date; // no date line: the back link takes its place, so the top row is the same height with or without it
  return (
    <header className="ks-head">
      {!backInTop && back}
      {(date || showPill || lock || backInTop) && (
        <div className="ks-top">
          {backInTop ? back : date ? <span className="t-label t-raw ks-date">{dateLine(now, !phone)}</span> : <span />}
          <div className="ks-pills">
            {phone && onSearch && (
              <button type="button" className="ks-iconbtn" aria-label={t('Search or do')} aria-haspopup="dialog" onClick={onSearch}><Icon icon={SearchGlyph} size={18} /></button>
            )}
            {extra}
            {lock}
            {showPill}
          </div>
        </div>
      )}
      <div className="ks-hero" data-mascot={mascot ? '' : undefined} data-aside={aside ? '' : undefined}>
        <div className="ks-hero-text">
          <h1 id={id} tabIndex={-1} className="t-greeting t-raw" data-display={display || undefined}>{title}</h1>
          {lead && <p className="ks-lead">{lead}</p>}
        </div>
        {aside && <div className="ks-aside">{aside}</div>}
        {mascot && <div className="ks-mascot" aria-hidden="true">{mascot(phone ? 40 : 112)}</div>}
      </div>
    </header>
  );
}
