import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState } from 'react';
import { Btn } from '../kit';
import { toast } from '../feedback';
import { reduced } from '../hooks';
import { t } from '../i18n';
import { useSheetDrag } from './sheetDrag';
import './quickcapture.css';

type Props = { open: boolean; onClose: () => void; capture: (text: string) => Promise<void> };

const KEPT_MS = 300; // the ember fill, then the sheet closes

/** The phone's quick capture: one box, Keep saves it (the same call as the desktop box), Esc closes. A kept thought fills the button with ember once, then the sheet closes. */
export default function QuickCapture({ open, onClose, capture }: Props) {
  const [busy, setBusy] = useState(false), [kept, setKept] = useState(false);
  const box = useRef<HTMLTextAreaElement>(null);
  const grip = useSheetDrag(onClose);
  const keep = async () => {
    const text = box.current?.value.trim() ?? '';
    if (!text || busy) return;
    setBusy(true);
    try {
      await capture(text);
      toast(t('Kept.'));
      if (!reduced()) {
        setKept(true);
        await new Promise((r) => setTimeout(r, KEPT_MS));
        setKept(false);
      }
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
          <span className="ks-grab" aria-hidden="true" {...grip} />
          <Dialog.Title render={<h2 />} className="ks-sheet-title ks-grip" {...grip}>{t('Keep a thought')}</Dialog.Title>
          <textarea
            ref={box} className="ks-capture-box" rows={4} aria-label={t('Keep a thought')} placeholder={t('Write it or paste it.')}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); void keep(); } }}
          />
          <div className="ks-sheet-acts">
            <Btn variant="ghost" data-sound="skip" onClick={onClose}>{t('Cancel')}</Btn>
            <Btn variant="primary" className="ks-keep-btn" data-done={kept || undefined} data-sound="keep" aria-busy={busy && !kept ? true : undefined} onClick={() => void keep()}>{t('Keep')}</Btn>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
