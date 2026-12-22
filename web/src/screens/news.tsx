import { BookOpen, Compass, Sparkles } from 'lucide-react';
import { useState } from 'react';
import DialogSheet from '../DialogSheet';
import { Icon } from '../kit';
import { Button } from '../settings/ui';
import { t } from '../i18n';

export type News = { version: string; items: string[]; do?: string[] };

const ICONS = [Sparkles, Compass, BookOpen];

/** The first sentence of a line of the changelog (the whole line when it has no full stop). */
const oneSentence = (s: string) => /^.+?[.!?](?=\s|$)/.exec(s)?.[0] ?? s;

/* What's new in Keepfold X: a sheet over Status, shown once per version. The newest version's first three lines,
   one sentence and one icon each; "All changes" opens the full changelog in the same sheet. Got it (`pending`, after an update)
   records it; Close or Esc hides it for now. `gone` then moves focus to the h1. Lines are text. */
export default function WhatsNew({ entries, pending, onGotIt, gone }: {
  entries: News[]; pending: boolean; onGotIt: () => Promise<boolean>; gone: () => void;
}) {
  const [all, setAll] = useState(false);
  const head = entries[0];
  return (
    <DialogSheet open onClose={gone} id="whats-new" titleId="whats-new-h" bodyId="whats-new-body"
      title={t('What’s new in Keepfold {version}', { version: head.version })}
      footer={<>
        <Button variant="quiet" aria-expanded={all} onClick={() => setAll(!all)}>{all ? t('Fewer changes') : t('All changes')}</Button>
        {pending
          ? <Button variant="primary" onClick={async () => { if (await onGotIt()) gone(); }}>{t('Got it')}</Button>
          : <Button variant="secondary" onClick={gone}>{t('Close')}</Button>}
      </>}>
      {!all ? (
        <ul className="st-news-list" data-user-content>
          {head.items.slice(0, 3).map((x, i) => (
            <li key={i}><Icon icon={ICONS[i % ICONS.length]} size={20} /><span>{oneSentence(x)}</span></li>
          ))}
        </ul>
      ) : entries.map((e) => (
        <div className="pad" key={e.version}>
          <h3 className="st-news-v">{t('Keepfold {version}', { version: e.version })}</h3>
          <ul data-user-content>{e.items.map((x, i) => <li key={i}>{x}</li>)}</ul>
          {e.do && e.do.length > 0 && (
            <>
              <p className="st-strong">{t('What to do')}</p>
              <ol data-user-content>{e.do.map((x, i) => <li key={i}>{x}</li>)}</ol>
            </>
          )}
        </div>
      ))}
    </DialogSheet>
  );
}
