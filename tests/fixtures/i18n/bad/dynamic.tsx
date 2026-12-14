import { t, tn } from './i18n';

const name = 'x';
export const a = t(name);
export const b = tn(1, 'one thing', name);
export const c = t(`hello ${name}`);
export const d = t('con' + 'cat');
