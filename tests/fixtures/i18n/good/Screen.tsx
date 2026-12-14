import { t, tn, tc, tr as trans } from './i18n';

export default ({ n, name }: { n: number; name: string }) => (
  <div>
    <h1>{t('Today’s wrap-up')}</h1>
    <p>{tn(n, '{n} page', '{n} pages')}</p>
    <button>{tc('button', 'Open')}</button>
    <p>{trans('Press {key} to save', { key: <kbd>S</kbd> })}</p>
    <p>{t(`Template text`)}</p>
    <p>{t('Literal {{braces}} for {name}', { name })}</p>
  </div>
);
