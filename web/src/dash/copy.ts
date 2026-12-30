import { toast } from '../feedback';
import { t } from '../i18n';

// Copy text to the clipboard, then say so. The fallback is a hidden textarea and execCommand (a
// file page or a browser that refuses the clipboard API). A failure is an error toast.
function fallbackCopy(text: string): boolean {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.setProperty('position', 'fixed');
  ta.style.setProperty('opacity', '0');
  document.body.append(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

export async function copyText(text: string, say = true): Promise<boolean> {
  let ok = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch {
    ok = false;
  }
  if (!ok) ok = fallbackCopy(text);
  if (ok) say && toast(t('Copied.'));
  else toast.error(t('Copy failed. Select the text and copy it.'));
  return ok;
}
