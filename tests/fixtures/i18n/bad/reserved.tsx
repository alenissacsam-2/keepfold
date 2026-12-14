import { t, tc, tn } from './i18n';

export const a = t('left | right');
export const b = tc('button', 'x::y');
export const c = t('ctx::Open');
export const d = tc('Button', 'Open');
export const e = t('bad {1} placeholder');
export const f = tn(2, 'one | two', 'others');
