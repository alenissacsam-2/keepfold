import { confirmDialog } from './feedback';
import { t } from './i18n';

/** The ask before a prepared update restarts Keepfold (the header chip and Status's "Restart to update"). Cancel does nothing.
 *  Which AI apps are busy is only known after the apply runs; Status then asks again, naming them (updates.tsx closePrograms). */
export const confirmRestart = (run: () => unknown) => confirmDialog({
  title: t('Restart Keepfold to update?'), ok: t('Restart to update'),
  body: <p className="soft">{t('Keepfold closes, installs the update and reopens when it is done. AI apps connected to Keepfold may need a restart.')}</p>,
  run,
});
