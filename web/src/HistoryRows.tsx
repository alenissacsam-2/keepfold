/* HistoryRows: the browser profiles of "Past history" (Browsing, R8) and Setup's Add your history card (R5): one checkbox row per
   profile, its visit count in tabular figures, then Scan and Import. The `untick` set is page-wide, so a profile unticked in one
   place is unticked in the other (app.js untick/seeded). It is seeded once from browse.skip_profiles; the user's clicks win after.
   Counts and states only: a profile row never shows a page, a title or an address. */
import { t, tn } from './i18n';
import { Row, State } from './kit';
import { Button, lead as leads } from './settings/ui';
import { job } from './actions';
import { toast } from './feedback';
import { loadSection } from './lifecycle';

export type Source = { key: string; browser: string; profile: string; skip?: boolean; visits?: number | null; first?: string; last?: string; dropped?: number; private?: number; error?: string };
export type History = { available?: boolean; imported?: string | null; scanned?: boolean; sources: Source[] };

const BROWSERS: Record<string, string> = { chrome: 'Chrome', edge: 'Edge', brave: 'Brave', comet: 'Comet', chromium: 'Chromium', firefox: 'Firefox' };
export const untick = new Set<string>();
const seeded = new Set<string>();
function seedUntick(h: History) {
  for (const s of h.sources) {
    if (!seeded.has(s.key)) {
      seeded.add(s.key);
      if (s.skip) untick.add(s.key);
    }
  }
}

/** Import what is ticked: only new visits (the import skips the days it has). `from` is the section that asked. */
export function importTicked(h: History, from: string) {
  seedUntick(h);
  const all = h.sources.map((s) => s.key), keys = all.filter((k) => !untick.has(k));
  if (!keys.length) {
    toast(t('Tick at least one browser.'));
    return undefined;
  }
  return job('/api/browse/import', { sources: keys, skip: all.filter((k) => untick.has(k)), from });
}

function Profile({ s, from }: { s: Source; from: string }) {
  const counted = s.visits != null;
  const sub = s.error ? t('Could not be read; close that browser and scan again.')
    : !counted ? t('Not counted yet: Scan reads the counts only.')
      : s.first ? t('From {first} to {last}. The privacy filter would leave out {dropped} and keep {private} private.', { first: s.first, last: s.last, dropped: s.dropped, private: s.private }) : t('No visits.');
  return (
    <Row id={`h-${from}-${s.key.replace(/[^A-Za-z0-9]/g, '_')}`} label={`${BROWSERS[s.browser] || s.browser}, ${s.profile}`}
      check={{ checked: !untick.has(s.key), quiet: true, onChange: (next) => { if (next) untick.delete(s.key); else untick.add(s.key); } }}
      value={counted ? <span className="num">{tn(s.visits!, '{n} visits', '{n} visits')}</span> : null}
      detail={<span className="hrow-sub">{s.error && <State s="warn" word="" />}{sub}</span>} />
  );
}

/** `lead` (the default) makes Import the primary button; a page whose one primary is elsewhere passes false. */
export default function HistoryRows({ hist, from, lead = true }: { hist?: History | null; from: string; lead?: boolean }) {
  if (!hist || !hist.available) return <p className="pad soft">{t('Not available in this version yet.')}</p>;
  const intro = <p className="pad soft">{t('Keepfold can read the history your browsers already keep, on this computer only, and turn it into private day pages. The first time can take a while. If the local model is on, it writes the day summaries; when its time budget runs out, later days get simple rule-made lines.')}</p>;
  if (!hist.sources.length) {
    return (
      <>
        {intro}
        <p className="pad soft">{t('No browser history found on this computer (looked for Comet, Chrome, Edge, Brave and Firefox). Use one of them once, then look again.')}</p>
        <div className="hrow-foot"><Button onClick={() => loadSection(from === 'setup' ? 'setup' : 'browse')}>{t('Look again')}</Button></div>
      </>
    );
  }
  seedUntick(hist);
  return (
    <>
      {intro}
      {hist.sources.map((s) => <Profile key={s.key} s={s} from={from} />)}
      <p className="hrow-help">{t('Unticked profiles are also left out of the automatic imports.')}</p>
      <div className="hrow-foot">
        <Button onClick={() => job('/api/browse/scan', { from })}>{t('Scan (counts only)')}</Button>
        <Button variant={leads(lead)} onClick={() => importTicked(hist, from)}>{t('Import my past history')}</Button>
        <span className="hrow-sub">{hist.imported ? t('Last import {date}.', { date: hist.imported }) : t('Never imported.')}</span>
      </div>
    </>
  );
}
