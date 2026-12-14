import { t } from './other';

// a `t` that does not come from i18n is not a string call
export default ({ name }: { name: string }) => <p>{t(name)}</p>;
