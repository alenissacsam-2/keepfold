import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState } from 'react';
import { Btn } from '../kit';
import { toast } from '../feedback';
import { t } from '../i18n';

type Props = { open: boolean; onClose: () => void; capture: (text: string) => Promise<void> };

/** The phone's quick capture: one box, Keep saves it (the same call as the desktop box), Esc closes. */
export default function QuickCapture({ open, onClose, capture }: Props) {
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const keep = async () => {
    const text = box.current?.value.trim() ?? '';
    if (!text || busy) return;
    setBusy(true);
    try {
      await capture(text);
      toast(t('Kept.'));
      onClose();
    } catch (e) {
      toast.error((e as Error).message || t('Could not keep it. Try again.'));
    }
    setBusy(false);
  };
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim ks-sheet-scrim" />
        <Dialog.Popup className="ks-sheet" initialFocus={() => box.current}>
          <span className="ks-grab" aria-hidden="true" />
          <Dialog.Title render={<h2 />} className="ks-sheet-title">{t('Keep a thought')}</Dialog.Title>
          <textarea
            ref={box} className="ks-capture-box" rows={4} aria-label={t('Keep a thought')} placeholder={t('Write it, paste it, or say it.')}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); void keep(); } }}
          />
          <div className="ks-sheet-acts">
            <Btn variant="ghost" data-sound="skip" onClick={onClose}>{t('Cancel')}</Btn>
            <Btn variant="primary" data-sound="keep" aria-busy={busy || undefined} onClick={() => void keep()}>{t('Keep')}</Btn>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
