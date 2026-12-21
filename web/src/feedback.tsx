import { t } from './i18n';
import { AlertDialog } from '@base-ui/react/alert-dialog';
import { Toast } from '@base-ui/react/toast';
import { animate } from 'motion';
import { Check, X } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { app } from './state';
import Btn from './kit/Btn';
import { flash } from './eyes';
import { reduced } from './hooks';
import { createStore, useStore } from './store';

/* ---- toast: one at a time, bottom right above the job line (X2) ---- */
const manager = Toast.createToastManager();
let current: string | undefined;
let endsAt = 0; // when the current toast would go (for the 1 s a held toast keeps on release)
let heldAt = 0; // when the hold began (0: not held); Base UI's timer is paused meanwhile
const live = createStore({ on: false }); // a visible toast is being read already
type ToastOpts = { long?: boolean; kind?: 'error' | 'ok'; action?: [string, () => void] };

/** kind: 'error' (role alert, 6 s) or 'ok'; long: 6 s; action: a button after the text. */
export function toast(msg: string, o: ToastOpts = {}) {
  if (current) manager.close(current); // one message at a time
  // durations as app.js: errors and `long` 6 s, the rest min(4 s, 2.5 s + 25 ms per character)
  const timeout = o.long || o.kind === 'error' ? 6000 : Math.min(4000, 2500 + 25 * msg.length);
  endsAt = Date.now() + timeout;
  if (heldAt) heldAt = Date.now(); // a toast added under the pointer starts paused
  const id: string = manager.add({
    title: msg,
    type: o.kind ?? 'info',
    // never `high`: Base UI would hide such a toast from assistive tech until its region has focus,
    // with focusable buttons inside. Our own live regions (below) say every toast, an error assertively.
    priority: 'low',
    timeout,
    actionProps: o.action ? { children: o.action[0], onClick: () => { manager.close(id); o.action?.[1](); } } : undefined,
    onClose: () => {
      if (current === id) {
        current = undefined;
        live.set({ on: false });
        drain();
      }
    },
  });
  current = id;
  live.set({ on: true });
  say(msg, o.kind === 'error');
}
toast.error = (msg: string) => toast(msg, { kind: 'error' });
toast.ok = (msg: string) => toast(msg, { kind: 'ok' });

// A toast being held (pointer over it, focus in it) keeps at least 1 s once let go: app.js's
// toastHold, Math.max(1000, toastEnd - Date.now()). Base UI pauses and resumes its timer itself;
// when less than 1 s is left at the moment of the hold, the timer is set to 1 s (+50 ms for the
// pause that follows).
// The time held is added back on release, so a second hold sees the true time left (a stale endsAt
// would cut a toast with seconds left down to 1 s).
// shortcut: hover and focus share one hold, so letting go of one while the other still holds counts
// the rest as running; upgrade to a hover+focus count if that ever cuts a toast short.
function hold() {
  if (!current || heldAt) return;
  heldAt = Date.now();
  if (endsAt - heldAt >= 1000) return;
  endsAt = heldAt + 1050;
  manager.update(current, { timeout: 1050 });
}
function release() {
  if (!heldAt) return;
  endsAt += Date.now() - heldAt;
  heldAt = 0;
}

// one toast at a time (limit 1): Base UI hides a Close button that is not expanded or focused, though it stays tabbable (axe aria-hidden-focus), so keep it exposed
function ToastList() {
  const { toasts } = Toast.useToastManager();
  return toasts.map((ti) => (
    <Toast.Root key={ti.id} toast={ti} className="toast">
      {ti.type === 'error' && <span className="toast-torn" aria-hidden="true" />}
      <Toast.Content className="toast-body">
        <Toast.Title className="toast-msg" />
        {ti.actionProps && <Toast.Action className="k-btn" data-variant="secondary" data-sm="" />}
        <Toast.Close className="toast-x" aria-label={t('Close the message')} aria-hidden={false}>
          <X size={16} strokeWidth={1.75} aria-hidden="true" />
        </Toast.Close>
      </Toast.Content>
    </Toast.Root>
  ));
}
/* The toast has one provider for the page (ToastProvider, in App) and one viewport. A modal sheet (DialogSheet) marks
   everything outside it aria-hidden and keeps focus inside, which would hide the toast and make its buttons unreachable.
   So while a sheet is open the one viewport is portalled into the sheet's popup (the slot DialogSheet hands to
   setToastSlot) instead of the page: same toasts, announced and focusable. One viewport only: Base UI keeps one viewport ref. */
const slot = createStore({ el: null as HTMLElement | null });
/** DialogSheet's callback ref for the place in its popup where toasts show (null when the popup goes). */
export const setToastSlot = (el: HTMLElement | null) => slot.set({ el });

export function ToastProvider({ children }: { children: ReactNode }) {
  return <Toast.Provider toastManager={manager} limit={1}>{children}</Toast.Provider>;
}
export function ToastHost() {
  const el = useStore(slot).el;
  return (
    <Toast.Portal key={el ? 'sheet' : 'page'} container={el ?? undefined}>
      {/* aria-live off: the toast is said once, by the live regions below */}
      <Toast.Viewport className={el ? 'toasts toasts-in' : 'toasts'} aria-live="off" onMouseEnter={hold} onFocus={hold} onMouseLeave={release} onBlur={release}>
        <ToastList />
      </Toast.Viewport>
    </Toast.Portal>
  );
}

/* ---- live regions: Saved, Copied and every toast are said through two visually hidden regions
   (polite, and assertive for an error), so a screen reader hears each once ---- */
const ann = createStore({ polite: '', assertive: '' });
function say(msg: string, assertive = false) {
  const k = assertive ? 'assertive' : 'polite';
  ann.set({ [k]: msg });
  setTimeout(() => {
    if (ann.get()[k] === msg) ann.set({ [k]: '' });
  }, 1500);
}
// Words that must be heard but were not the toast's own (a step that turned done while "Saved" showed) wait for the toast
// to go, then are said; a later toast that is up by then makes them wait again.
const queued: string[] = [];
function drain() {
  setTimeout(() => {
    if (!live.get().on && queued.length) say(queued.splice(0).join(' '));
  }, 0);
}
/** Like announce, but never dropped: said at once, or after the toast on screen is gone. */
export function announceLater(msg: string) {
  if (!live.get().on) say(msg);
  else queued.push(msg);
}
/** A short confirmation (Saved, Copied), skipped while a visible toast is being said already. */
export function announce(msg: string) {
  if (live.get().on) return;
  say(msg);
}
/** The two live regions. `sheet`: the pair inside a sheet's popup (the page's pair is aria-hidden while a modal is open). */
export function Announcer({ sheet }: { sheet?: boolean }) {
  const t = useStore(ann);
  const s = sheet ? '-sheet' : '';
  return (
    <>
      <div id={`announce${s}`} className="visually-hidden" role="status" aria-live="polite">{t.polite}</div>
      <div id={`alert${s}`} className="visually-hidden" role="alert">{t.assertive}</div>
    </>
  );
}

/* ---- save pulse: the saved element pulses once, a vermilion slip flies to the rail eyes, the
   eyes go happy. Reduced motion: no pulse, no flight, the eyes are happy for 1 s ---- */
export function savePulse(el?: Element | null) {
  announce('Saved');
  const eyes = document.querySelector('[data-eyes]');
  if (reduced() || !el || !eyes) {
    flash('saving', 1000);
    return;
  }
  animate(el, { scale: [1, 1.03, 1] }, { duration: 0.3 });
  const a = el.getBoundingClientRect(), b = eyes.getBoundingClientRect();
  const slip = document.createElement('div');
  slip.className = 'slip';
  slip.setAttribute('aria-hidden', 'true');
  slip.style.setProperty('left', `${a.left + a.width / 2 - 4}px`);
  slip.style.setProperty('top', `${a.top + a.height / 2 - 6}px`);
  document.body.append(slip);
  animate(slip, { x: [0, b.left + b.width / 2 - (a.left + a.width / 2)], y: [0, b.top + b.height / 2 - (a.top + a.height / 2)], opacity: [1, 1, 0] },
    { duration: 0.3, ease: [0.22, 1, 0.36, 1] }).then(() => {
    slip.remove();
    flash('saving', 1000);
  });
}

/* The saved mark: a check and "Saved" beside a control for 1.5 s (a setting saved on change), plus the
   pulse above. `const [on, saved] = useSaved()`, `<SavedMark on={on} />` beside the control, `saved(el)`. */
export function useSaved(): [boolean, (el?: Element | null) => void] {
  const [on, set] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  return [on, (el) => {
    savePulse(el);
    set(true);
    clearTimeout(t.current);
    t.current = window.setTimeout(() => set(false), 1500);
  }];
}
export function SavedMark({ on }: { on: boolean }) {
  return on ? (
    <span className="saved" aria-hidden="true">
      <Check size={14} strokeWidth={1.75} aria-hidden="true" />
      {t('Saved')}
    </span>
  ) : null;
}

/* ---- confirm (R14): one alert dialog for the page. Hold to confirm (600 ms) only where a caller
   says so: delete chats, uninstall, Forget and Remove actions. The hold is for a pointer: Enter or Space on the focused button, and a
   bare click from a switch or a screen reader, confirm at once. cancelFirst: Cancel takes focus first without a hold ---- */
export type ConfirmSpec = { title: string; ok: string; body?: ReactNode; run: () => unknown; hold?: boolean; cancelFirst?: boolean };
const cf = createStore({ spec: null as ConfirmSpec | null });
export const confirmDialog = (spec: ConfirmSpec) => cf.set({ spec });
export const closeConfirm = () => cf.set({ spec: null });
export const HOLD_MS = 600;

function HoldButton({ label, done }: { label: string; done: () => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const run = useRef({ raf: 0, fire: 0, t0: 0 });
  const touched = useRef(false); // a pointer went down on this button: its click is not a bare activation
  const stop = () => {
    const r = run.current;
    cancelAnimationFrame(r.raf);
    clearTimeout(r.fire);
    r.t0 = 0;
    ref.current?.style.setProperty('--hold', '0');
  };
  const start = () => {
    const r = run.current;
    if (r.t0) return;
    r.t0 = performance.now();
    const tick = () => {
      ref.current?.style.setProperty('--hold', String(Math.min(1, (performance.now() - r.t0) / HOLD_MS)));
      r.raf = requestAnimationFrame(tick);
    };
    tick();
    r.fire = window.setTimeout(() => {
      stop();
      done();
    }, HOLD_MS);
  };
  useEffect(() => stop, []);
  const key = (e: React.KeyboardEvent) => e.key === 'Enter' || e.key === ' ';
  return (
    <button
      ref={ref}
      id="confirm-ok"
      type="button"
      className="k-btn hold"
      data-variant="primary"
      aria-describedby="hold-hint"
      onPointerDown={(e) => {
        touched.current = true;
        if (e.button !== 0) return;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        start();
      }}
      onPointerUp={stop}
      onPointerCancel={stop}
      onKeyDown={(e) => {
        if (!key(e)) return;
        e.preventDefault();
        // the plain way for a keyboard: Enter or Space acts at once (Cancel has the focus first, so a stray key never gets here)
        if (!e.repeat) {
          stop();
          done();
        }
      }}
      onKeyUp={(e) => {
        if (!key(e)) return;
        e.preventDefault(); // Space would click on release
      }}
      onBlur={() => {
        stop();
        touched.current = false;
      }}
      onClick={(e) => {
        e.preventDefault();
        // a bare activation (a screen reader or a switch sends a click with no pointer or key before
        // it, detail 0): the dialog is already the confirmation, so it acts at once. The pointer
        // keeps the 600 ms hold; a key acts at once (onKeyDown).
        if (e.detail === 0 && !touched.current) {
          stop();
          done();
        }
        touched.current = false;
      }}
    >
      <span className="hold-fill" aria-hidden="true" />
      <span className="hold-label">{label}</span>
    </button>
  );
}

/* One confirm for the page. While a sheet is open the confirm is drawn inside the sheet's popup (DialogSheet passes
   inSheet), so Base UI sees one dialog nested in the other: two unrelated modals would fight over focus without end. */
export function ConfirmHost({ inSheet }: { inSheet?: boolean }) {
  const spec = useStore(cf).spec;
  const sheetOpen = useStore(slot).el !== null;
  const gone = useStore(app).gone;
  const last = useRef<ConfirmSpec | null>(null);
  if (spec) last.current = spec; // the text stays while the dialog fades out
  useEffect(() => {
    if (gone) closeConfirm(); // gone() closes any open dialog
  }, [gone]);
  const s = last.current;
  if (sheetOpen !== !!inSheet) return null; // the one that matches where the page is
  return (
    <AlertDialog.Root open={!!spec} onOpenChange={(o) => !o && closeConfirm()}>
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="scrim" />
        <AlertDialog.Popup className="dialog" aria-modal="true" initialFocus={() => document.getElementById(s?.hold || s?.cancelFirst ? 'confirm-no' : 'confirm-ok')}>
          {s && (
            <>
              <AlertDialog.Title className="dialog-title">{s.title}</AlertDialog.Title>
              <AlertDialog.Description render={<div />} className="dialog-body">
                {s.body}
              </AlertDialog.Description>
              <div className="dialog-actions">
                {s.hold && <span id="hold-hint" className="hold-hint">{t('Press and hold, or press Enter')}</span>}
                <AlertDialog.Close id="confirm-no" className="k-btn" data-variant="secondary">
                  {t('Cancel')}
                </AlertDialog.Close>
                {s.hold ? (
                  <HoldButton label={s.ok} done={() => { closeConfirm(); s.run(); }} />
                ) : (
                  <Btn id="confirm-ok" variant="primary" sm onClick={() => { closeConfirm(); return Promise.resolve(s.run()); }}>
                    {s.ok}
                  </Btn>
                )}
              </div>
            </>
          )}
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
