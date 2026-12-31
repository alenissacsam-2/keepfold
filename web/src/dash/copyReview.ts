import { toast } from '../feedback';
import { t } from '../i18n';
import { copyText } from './copy';
import { dash } from './store';

/** Put /keepfold review on the clipboard and say where it goes. With no AI app connected there is nowhere to paste it yet: the toast offers the Connect step. */
export async function copyReview(): Promise<void> {
  if (!(await copyText('/keepfold review', false))) return; // copyText says what failed
  if (dash.get().home?.connected === true) toast.ok(t('Copied. Paste it into Claude or another connected AI app.'));
  else toast(t('Copied. No AI app is connected yet, so connect one to paste it into.'), { kind: 'ok', long: true, action: [t('Connect'), () => { location.hash = '#connect'; }] });
}
