import { Component, type ReactNode } from 'react';
import { api, embedded } from './api';
import { crashFields, reportCrash } from './errorlog';
import { t } from './i18n';
import './crash.css';

/** The top of the page: when something below throws, this window shows a calm fallback instead of a blank one, and the crash log
 *  gets the error's type and file:line. It uses plain elements on purpose: the kit may be what broke. */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean; report: string }> {
  state = { failed: false, report: '' };
  // the copy-able report is the error's type and file:line only, never its message (a message can quote a note)
  static getDerivedStateFromError(e: unknown) {
    const { type, where } = crashFields(e);
    return { failed: true, report: `Keepfold ${type} at ${where}` };
  }
  componentDidCatch(e: unknown) {
    if (!embedded()) reportCrash(e, (p, b) => api(p, b, false, true)); // the snapshot has no server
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
