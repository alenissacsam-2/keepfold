import { TriangleAlert } from 'lucide-react';
import { useState } from 'react';
import { isWatching, tryAgain } from './api';
import { Btn } from './kit';
import { t } from './i18n';

/** The app has stopped (or Quit, or lost its key): an icon, one sentence, and Try again while the page is still asking the app. The
 *  sentence keeps its own element (#gone, a live alert); the shell is inert behind it. */
export default function GoneBanner({ text }: { text: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="gone-bar">
      <TriangleAlert size={20} strokeWidth={1.75} aria-hidden="true" focusable="false" />
      <p id="gone" className="gone" role="alert">{text}</p>
      {isWatching() && (
        <Btn sm disabled={busy} onClick={() => { setBusy(true); void tryAgain().finally(() => setBusy(false)); }}>{t('Try again')}</Btn>
      )}
    </div>
  );
}
