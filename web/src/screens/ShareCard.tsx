import { useEffect, useRef, useState, type Ref } from 'react';
import { Dialog } from '@base-ui/react/dialog';
import { Btn, Status } from '../kit';
import { api } from '../api';
import DialogSheet from '../DialogSheet';
import { t } from '../i18n';
import { H_PX, W_PX, drawCard, inkFromPage, loadFonts, type CardData, type CardWords } from './cardArt';
import './shareCard.css';

/* The "Make a share card" button of the Wrap-up page and its dialog: a preview of "Your year in Keepfold" and Save image. The card is drawn here, on a
   canvas, from the numbers of GET /api/share-card; Save image is a PNG from the canvas and a download link. Nothing is uploaded and no link is made. */

const words = (): CardWords => ({ kept: t('memories kept'), solid: t('topics Solid'), days: t('days active'), reviews: t('reviews done') });

function Canvas({ card, canvas }: { card: CardData; canvas: Ref<HTMLCanvasElement> }) {
  const own = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    let live = true;
    const ink = inkFromPage(), w = words(), ctx = own.current?.getContext('2d');
    void loadFonts(card, w, ink).then(() => live && ctx && drawCard(ctx, card, w, ink));
    return () => {
      live = false;
    };
  }, [card]);
  const label = t('Your year in Keepfold: {kept} memories kept, {solid} topics Solid, {days} days active, {reviews} reviews done',
    { kept: card.kept, solid: card.solid, days: card.days_active, reviews: card.reviews });
  return <canvas ref={(el) => { own.current = el; if (typeof canvas === 'function') canvas(el); else if (canvas) canvas.current = el; }} className="sc-canvas" width={W_PX} height={H_PX} role="img" aria-label={label} />;
}

/** Saves the canvas as a PNG through a download link made in the page (a blob: link, so no request leaves and no CSP source is needed). */
const savePng = (canvas: HTMLCanvasElement, year: number) => new Promise<void>((done) => {
  canvas.toBlob((blob) => {
    if (blob) {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `keepfold-${year}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }
    done();
  }, 'image/png');
});

export default function ShareCard() {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<{ card?: CardData; err?: string }>({});
  const canvas = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    if (!open) return;
    let live = true; // the numbers are read each time the dialog opens: the day may have moved
    api('/api/share-card').then((card) => live && setState({ card }), (e: Error) => live && setState({ err: e.message }));
    return () => {
      live = false;
    };
  }, [open]);
  const { card, err } = state;
  return (
    <>
      <Btn sm variant="ghost" onClick={() => setOpen(true)}>{t('Make a share card')}</Btn>
      <DialogSheet
        open={open}
        onClose={() => setOpen(false)}
        id="share-card"
        title={t('Your year in Keepfold')}
        footer={<>
          <Dialog.Close className="k-btn" data-sm data-variant="secondary">{t('Close')}</Dialog.Close>
          <Btn sm variant="primary" onClick={() => canvas.current && card ? savePng(canvas.current, card.year) : undefined}>{t('Save image')}</Btn>
        </>}
      >
        <div className="sc-body">
          {err ? <Status s="bad" word={err} /> : card ? <Canvas card={card} canvas={canvas} /> : <Status s="off" word={t('Loading…')} />}
          <p className="k-cap">{t('Made on this computer from counts only. No titles, topics or names, and nothing is uploaded.')}</p>
        </div>
      </DialogSheet>
    </>
  );
}
