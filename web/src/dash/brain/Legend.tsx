import { t } from '../../i18n';

// The key to the map, in a matte tile under the card: the one coral dot, the hollow ring and the size.
export default function Legend() {
  return (
    <div className="bk-legend k-tile" role="group" aria-label={t('Key')}>
      <span><b className="bk-key-coral" aria-hidden="true" />{t('Kept in the last hour')}</span>
      <span><b className="bk-key-ring" aria-hidden="true" />{t('Due')}</span>
      <span>{t('Bigger star: more recalled')}</span>
    </div>
  );
}
