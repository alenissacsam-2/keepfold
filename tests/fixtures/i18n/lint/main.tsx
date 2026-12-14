import { t } from './i18n';

export default ({ n, cond }: { n: number; cond: boolean }) => (
  <div title="Hello there" aria-label={t('Open')}>
    Plain words <b>{t('ok')}</b> {'literal in braces'} {cond ? 'Yes' : t('No')}
    <img alt="" /> <span>·</span> <input placeholder={`Type here`} />
    <a href="https://example.org" className="btn">{n}</a>
  </div>
);
