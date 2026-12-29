import { t } from './i18n';
import { AlertDialog } from '@base-ui/react/alert-dialog';
import { Toast } from '@base-ui/react/toast';
import { animate } from 'motion';
import { Check, CircleAlert, X } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { app } from './state';
import Btn from './kit/Btn';
import { flash } from './eyes';
import { reduced, useHtmlFlag } from './hooks';
import { createStore, useStore } from './store';
import { evictFor, isSticky, type Shown } from './toastSlots';

/* ---- toast: two at a time, bottom right above the job line (X2) ---- */
const manager = Toast.createToastManager();
let current: string | undefined;
let endsAt = 0; // when the current toast would go (for the 1 s a held toast keeps on release)
let heldAt = 0; // when the hold began (0: not held); Base UI's timer is paused meanwhile
const live = createStore({ on: false }); // a visible toast is being read already
type ToastOpts = { long?: boolean; kind?: 'error' | 'ok'; action?: [string, () => void]; receipt?: boolean; ms?: number; onClose?: () => void };
type ToastData = { p?: number; receipt?: true };

// Two toasts at most (ToastProvider's limit). The slot rules (sticky toasts, eviction) are in toastSlots.ts.
const shown: Shown[] = [];
function add(msg: string, o: ToastOpts, timeout: number, data?: ToastData): string {
  const sticky = isSticky(o.kind, !!o.action, timeout);
  const out = evictFor(shown, sticky);
  if (out === null) { say(msg); return ''; }
  out.forEach((s) => { shown.splice(shown.indexOf(s), 1); manager.close(s.id); }); // gone from the count now, not when its exit ends
  endsAt = timeout ? Date.now() + timeout : Infinity; // a progress toast never times out, so a hold cannot cut it short
  if (heldAt) heldAt = Date.now(); // a toast added under the pointer starts paused
  const id: string = manager.add({
    title: msg,
    type: o.kind ?? 'info',
    // never `high`: Base UI would hide such a toast from assistive tech until its region has focus,
    // with focusable buttons inside. Our own live regions (below) say every toast, an error assertively.
    priority: 'low',
    timeout,
    data,
    actionProps: o.action ? { children: o.action[0], onClick: () => {
      const at = shown.findIndex((s) => s.id === id);
      if (at >= 0) shown.splice(at, 1); // its slot is free now, so the action's own toast ("Undone.") is not turned away by a full count
      o.action?.[1]();
      manager.close(id);
    } } : undefined,
    onClose: () => {
      o.onClose?.();
      const at = shown.findIndex((s) => s.id === id);
      if (at >= 0) shown.splice(at, 1);
      if (current === id) current = undefined;
      if (!shown.length) { // the last one on screen is gone: the live region is free again
        live.set({ on: false });
        drain();
      }
    },
  });
  current = id;
  document.documentElement.dataset.toasted = ''; // the page keeps the toasts' room until the next place is drawn (scroll.ts), so a toast leaving never shortens it
  shown.push({ id, sticky });
  live.set({ on: true });
  say(msg, o.kind === 'error');
  return id;
}

/** kind: 'error' (role alert, 6 s) or 'ok'; long: 6 s; action: a button after the text; receipt: a memory receipt, one compact line that is easy to screenshot. */
export function toast(msg: string, o: ToastOpts = {}) {
  // durations as app.js: errors and `long` 6 s, the rest min(4 s, 2.5 s + 25 ms per character)
  return add(msg, o, o.ms ?? (o.long || o.kind === 'error' ? 6000 : Math.min(4000, 2500 + 25 * msg.length)), o.receipt ? { receipt: true } : undefined);
}
toast.error = (msg: string) => toast(msg, { kind: 'error' });
toast.ok = (msg: string) => toast(msg, { kind: 'ok' });

/** What a screen gives answerQueue so an answer can be taken back. The answer's POST waits for its Undo toast: it goes when the toast closes (its 6 s, which
 *  the toast pauses while it is hovered or focused, a click on x, another toast), so Undo is never shown for an answer already sent. `undo` returns a way to
 *  close the toast at once (an early send). `window.__kfUndoMs` is the tests' dial (0: no hold, the POST goes at once; else the toast's length). */
export const undoable = {
  holdMs: () => (window as { __kfUndoMs?: number }).__kfUndoMs ?? 6000,
  undo(said: string, undo: () => void, closed: () => void, ms: number) {
    const id = toast(said, { ms, action: [t('Undo'), undo], onClose: closed });
    return () => manager.close(id);
  },
};

/** A toast that shows progress and then turns into its result in place: `const p = toast.progress('Downloading…'); p.set(0.4, 'Downloading 40%'); p.done('Ready')` (or `p.fail('Failed')`).
 *  Its bar fills left to right; it stays until `done` or `fail`. Said to assistive tech at 25, 50, 75 and 100 % only. */
toast.progress = (msg: string) => {
  const id = add(msg, {}, 0, { p: 0 });
  let said = 0;
  const end = (m: string, kind: 'ok' | 'error') => {
    const timeout = kind === 'error' ? 6000 : 3000;
    endsAt = Date.now() + timeout;
    const s = shown.find((x) => x.id === id);
    if (s) s.sticky = kind === 'error'; // a failed result stays until its 6 s; an ok one can be evicted like any info toast
    manager.update(id, { title: m, type: kind, timeout, data: undefined });
    say(m, kind === 'error');
  };
  return {
    set(p: number, label?: string) {
      const f = Math.min(1, Math.max(0, p));
      manager.update(id, { data: { p: f }, ...(label ? { title: label } : {}) });
      const q = Math.floor(f * 4);
      if (q > said) { said = q; if (label) say(label); }
    },
    done: (m: string) => end(m, 'ok'),
    fail: (m: string) => end(m, 'error'),
  };
};

// A toast being held (pointer over it, focus in it) keeps at least 1 s once let go: app.js's
// toastHold, Math.max(1000, toastEnd - Date.now()). Base UI pauses and resumes its timer itself;
// when less than 1 s is left at the moment of the hold, the timer is set to 1 s (+50 ms for the
// pause that follows).
// The time held is added back on release, so a second hold sees the true time left (a stale endsAt
// would cut a toast with seconds left down to 1 s).
// shortcut: hover and focus share one hold, so letting go of one while the other still holds counts
// the rest as running; upgrade to a hover+focus count if that ever cuts a toast short.
function hold() {
  if (!current || heldAt || endsAt === Infinity) return;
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

// two toasts at most (limit 2): Base UI hides a Close button that is not expanded or focused, though it stays tabbable (axe aria-hidden-focus), so keep it exposed
function ToastList() {
  const { toasts } = Toast.useToastManager();
  return toasts.map((ti) => (
    <Toast.Root key={ti.id} toast={ti} className="toast" data-receipt={(ti.data as ToastData | undefined)?.receipt ? '' : undefined}>
      <Toast.Content className="toast-body">
        {ti.type === 'error' && <CircleAlert className="toast-ic" size={18} strokeWidth={1.75} aria-hidden="true" />}
        <Toast.Title className="toast-msg" />
        {ti.actionProps && <Toast.Action className="k-btn" data-variant="secondary" data-sm="" />}
        <Toast.Close className="toast-x" aria-label={t('Close the message')} aria-hidden={false}>
          <X size={16} strokeWidth={1.75} aria-hidden="true" />
        </Toast.Close>
      </Toast.Content>
      {typeof (ti.data as { p?: number } | undefined)?.p === 'number' && (
        <span className="toast-bar" style={{ '--p': (ti.data as { p: number }).p } as React.CSSProperties} role="progressbar" aria-label={String(ti.title ?? '')}
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round((ti.data as { p: number }).p * 100)} />
      )}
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
  return <Toast.Provider toastManager={manager} limit={2}>{children}</Toast.Provider>;
}
// Docked pages (shell.css): the composer grows upward (attached files, long text) and Home's answer opens above the bar, so while a toast shows
// its distance from the screen bottom to the highest of them goes to --dock-clear, which lifts the stack clear of them.
// shortcut: only the docks that exist when the toast appears are watched; one mounted later is read at the next toast or resize.
function DockClear() {
  const n = Toast.useToastManager().toasts.length;
  useEffect(() => {
    if (!n) return;
    const root = document.documentElement;
    const docks = document.querySelectorAll('.ks-dock, .hm-answer');
    const set = () => {
      let clear = 0;
      for (const e of docks) {
        const r = e.getBoundingClientRect();
        if (r.height) clear = Math.max(clear, innerHeight - r.top);
      }
      root.style.setProperty('--dock-clear', clear + 'px');
    };
    set();
    const ro = new ResizeObserver(set);
    docks.forEach((e) => ro.observe(e));
    addEventListener('resize', set);
    return () => { ro.disconnect(); removeEventListener('resize', set); root.style.removeProperty('--dock-clear'); };
  }, [n > 0]);
  return null;
}
export function ToastHost() {
  const el = useStore(slot).el;
  return (
    <Toast.Portal key={el ? 'sheet' : 'page'} container={el ?? undefined}>
      {/* aria-live off: the toast is said once, by the live regions below */}
      <Toast.Viewport className={el ? 'toasts toasts-in' : 'toasts'} aria-live="off" onMouseEnter={hold} onFocus={hold} onMouseLeave={release} onBlur={release}>
        <DockClear />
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

/* ---- confirm (R14): one alert dialog for the page. An irreversible action is a HoldBtn (kit) that confirms by being held; this dialog is
   its screen-reader path and the confirm of everything else. cancelFirst: Cancel takes focus first ---- */
/** `alt`: an optional second answer, drawn between Cancel and the primary button. */
type ConfirmSpec = { title: string; ok: string; body?: ReactNode; run: () => unknown; cancelFirst?: boolean; alt?: { label: string; run: () => unknown } };
const cf = createStore({ spec: null as ConfirmSpec | null });
export const confirmDialog = (spec: ConfirmSpec) => cf.set({ spec });
const closeConfirm = () => cf.set({ spec: null });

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
        <AlertDialog.Popup className="dialog" aria-modal="true" initialFocus={() => document.getElementById(s?.cancelFirst ? 'confirm-no' : 'confirm-ok')}>
          <DialogFlag />
          {s && (
            <>
              <AlertDialog.Title className="dialog-title">{s.title}</AlertDialog.Title>
              <AlertDialog.Description render={<div />} className="dialog-body">
                {s.body}
              </AlertDialog.Description>
              <div className="dialog-actions">
                <AlertDialog.Close id="confirm-no" className="k-btn" data-variant="secondary">
                  {t('Cancel')}
                </AlertDialog.Close>
                {s.alt && (
                  <Btn id="confirm-alt" variant="secondary" onClick={() => { closeConfirm(); return Promise.resolve(s.alt!.run()); }}>
                    {s.alt.label}
                  </Btn>
                )}
                <Btn id="confirm-ok" variant="primary" onClick={() => { closeConfirm(); return Promise.resolve(s.run()); }}>
                  {s.ok}
                </Btn>
              </div>
            </>
          )}
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

/** Mounted inside the confirm dialog's popup, so html[data-dialog] holds while the popup is in the page (its exit included): tokens.css gives the glass under it a solid fill. */
function DialogFlag() {
  useHtmlFlag('dialog');
  return null;
}
