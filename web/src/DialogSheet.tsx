/* DialogSheet: the modal sheet for the egress dialog and the welcome guide (a Base UI Dialog, not an AlertDialog; the
   confirm and the hold-to-confirm stay in feedback.tsx). A sheet with the lift shadow and an 8 px radius, 560 px wide (640
   with `wide`) and at most 100vw - 32 px, at most 85vh high with the body scrolling; under 600 px it is a full-screen sheet.
   The backdrop is a scrim. The sheet scales in from .98 with a fade (260 ms) and out to .99 with a fade (180 ms, shorter than the enter,
   no scaleY, parts.css); a key opens and closes it with no motion, and reduced motion keeps the fade.
   Esc and a click outside close it (onClose). It is aria-modal; everything behind it is inert.

   The confirm dialog opens nested inside the popup, so a confirm over a sheet works (feedback.tsx ConfirmHost).
   The toast and its live regions live inside the popup while it is open (feedback.tsx SheetToasts), because a modal hides
   everything outside it from assistive tech: the toast shows over the body's foot, announced and focusable.

   Props:
     open          whether it shows
     onClose       Esc, the backdrop, or any Dialog.Close inside
     title         the h2 (21.5 px, 700); Dialog.Title, so the popup is labelled by it
     id            DOM id of the popup (#egress, #welcome)
     titleId       DOM id of the h2 (#egress-title, #wg-title)
     wide          640 px instead of 560 px
     head          above the title, not scrolling (the welcome guide's top row and its StepBar)
     footer        below the body, pinned, not scrolling (Close; Skip, Back and Next)
     keepOnBackdrop  a click on the backdrop does not close it (the welcome guide: a stray click would end it); Esc and the X still do
     initialFocus  () => element to focus on open; default: the first tabbable element
     bodyId        DOM id of the scrolling body (#egress-body)
     children      the body: it scrolls; give it no padding of its own if it holds settings rows (they bring theirs)
   The body starts at scrollTop 0 on every open (the popup is mounted fresh each time). */
import { Dialog } from '@base-ui/react/dialog';
import type { ReactNode } from 'react';
import { Announcer, ConfirmHost, setToastSlot } from './feedback';

type Props = {
  open: boolean; onClose: () => void; title: ReactNode; id?: string; titleId?: string; wide?: boolean;
  head?: ReactNode; footer?: ReactNode; keepOnBackdrop?: boolean; initialFocus?: () => HTMLElement | null; bodyId?: string; children: ReactNode;
};

export default function DialogSheet({ open, onClose, title, id, titleId, wide, head, footer, keepOnBackdrop, initialFocus, bodyId, children }: Props) {
  return (
    <Dialog.Root open={open} onOpenChange={(o, ev) => { if (o) return; if (keepOnBackdrop && ev.reason === 'outside-press') ev.cancel(); else onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim sheet-scrim" />
        <Dialog.Popup id={id} className="dsheet" data-wide={wide ? '' : undefined} initialFocus={initialFocus ? () => initialFocus() : undefined}>
          {head}
          <Dialog.Title render={<h2 tabIndex={-1} />} id={titleId} className="dsheet-title">{title}</Dialog.Title>
          <div className="dsheet-mid">
            <div className="dsheet-body" id={bodyId}>{children}</div>
            <div ref={setToastSlot} className="dsheet-toasts" />
          </div>
          {footer && <div className="dsheet-foot">{footer}</div>}
          <Announcer sheet />
          <ConfirmHost inSheet />
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
