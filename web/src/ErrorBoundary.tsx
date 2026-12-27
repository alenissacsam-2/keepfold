import { Component, type ReactNode } from 'react';
import { crashFields, reportCrash } from './errorlog';
import { t } from './i18n';
import './crash.css';

/** The top of the page: when something below throws, this window shows a calm fallback instead of a blank one, and the crash log
 *  gets the error's type and file:line. It uses plain elements on purpose: the kit may be what broke. `report` is the caller's
 *  own send (the app's api or the dashboard's dapi); none on a snapshot, which has no server. Keeping api.ts out of here keeps
 *  it out of the dashboard bundle. */
export default class ErrorBoundary extends Component<
  { children: ReactNode; report?: (path: string, body: unknown) => Promise<unknown> },
  { failed: boolean; report: string }
> {
  state = { failed: false, report: '' };
  // the copy-able report is the error's type and file:line only, never its message (a message can quote a note)
  static getDerivedStateFromError(e: unknown) {
    const { type, where } = crashFields(e);
    return { failed: true, report: `Keepfold ${type} at ${where}` };
  }
  componentDidCatch(e: unknown) {
    if (this.props.report) reportCrash(e, this.props.report);
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="k-crash" role="alert">
        <h1 className="k-crash-h">{t('Something went wrong.')}</h1>
        <p className="k-crash-p">{t('Your notes are safe.')}</p>
        <button type="button" className="k-btn" data-variant="primary" onClick={() => location.reload()}>{t('Reload')}</button>
        <button type="button" className="k-btn" data-variant="secondary" onClick={() => void navigator.clipboard?.writeText(this.state.report).catch(() => {})}>{t('Copy crash report')}</button>
      </main>
    );
  }
}
