import { useEffect, useRef } from 'react';
import { useStore } from '../../store';
import { t, tn } from '../../i18n';
import { dash } from '../store';
import { watchKeepOut } from './host';
import { modelOf, stageCounts } from './model';

// The title over the Brain tab's stage, in the brain and in the galaxy: the owner's name (the one name the home data
// carries) or "Your Keepfold", and a line of real counts. Both are React text, so a name with markup shows as written.
// It takes no pointer, and the hover card sits above it; the engine keeps its labels off it (watchKeepOut).
export default function StageTitle() {
  const { home } = useStore(dash);
  const ref = useRef<HTMLDivElement>(null);
  const c = home && stageCounts(modelOf(home)), name = typeof home?.owner?.name === 'string' ? home.owner.name.trim() : '';  // a blank name is no name
  const sub = c ? t('{pages}, {topics}, {links}', { pages: tn(c.pages, '{n} page', '{n} pages'), topics: tn(c.topics, '{n} topic', '{n} topics'), links: tn(c.links, '{n} link', '{n} links') }) : '';
  useEffect(() => (ref.current ? watchKeepOut(ref.current) : undefined), [name, sub]); // the text changes the box the engine keeps clear
  if (!home) return null;
  return (
    <div className="stage-title" ref={ref}>
      <p className="stage-name">{name || t('Your Keepfold')}</p>
      <p className="stage-sub tabular">{sub}</p>
    </div>
  );
}
