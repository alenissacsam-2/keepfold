import { AlertDialog } from '@base-ui/react/alert-dialog';
import { Toast } from '@base-ui/react/toast';
import { animate } from 'motion';
import { Check, X } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { app } from './state';
import Button from './Button';
import { flash } from './eyes';
import { reduced } from './hooks';
import { createStore, useStore } from './store';

/* ---- toast: one at a time, bottom right above the job line (X2) ---- */
const manager = Toast.createToastManager();
let current: string | undefined;
const live = createStore({ on: false }); // a visible toast is being read already
type ToastOpts = { long?: boolean; kind?: 'error' | 'ok'; action?: [string, () => void] };

/** kind: 'error' (role alert, 6 s) or 'ok'; long: 6 s; action: a button after the text. */
export function toast(msg: string, o: ToastOpts = {}) {
  if (current) manager.close(current); // one message at a time
  const id: string = manager.add({
    title: msg,
    type: o.kind ?? 'info',
    // durations as app.js: errors and `long` 6 s, the rest min(4 s, 2.5 s + 25 ms per character)
    timeout: o.long || o.kind === 'error' ? 6000 : Math.min(4000, 2500 + 25 * msg.length),
    priority: o.kind === 'error' ? 'high' : 'low',
    actionProps: o.action ? { children: o.action[0], onClick: () => { manager.close(id); o.action?.[1](); } } : undefined,
    onClose: () => {
      if (current === id) {
        current = undefined;
        live.set({ on: false });
      }
    },
  });
  current = id;
  live.set({ on: true });
}
toast.error = (msg: string) => toast(msg, { kind: 'error' });
toast.ok = (msg: string) => toast(msg, { kind: 'ok' });

function ToastList() {
  const { toasts } = Toast.useToastManager();
  return toasts.map((t) => (
    <Toast.Root key={t.id} toast={t} className="toast">
      {t.type === 'error' && <span className="toast-torn" aria-hidden="true" />}
      <Toast.Content className="toast-body">
        <Toast.Title className="toast-msg" />
        {t.actionProps && <Toast.Action className="btn btn-secondary" />}
        <Toast.Close className="toast-x" aria-label="Close the message">
          <X size={16} strokeWidth={1.75} aria-hidden="true" />
        </Toast.Close>
      </Toast.Content>
    </Toast.Root>
  ));
}
export function ToastHost() {
  return (
    <Toast.Provider toastManager={manager} limit={1}>
      <Toast.Portal>
        <Toast.Viewport className="toasts">
          <ToastList />
        </Toast.Viewport>
      </Toast.Portal>
    </Toast.Provider>
  );
}

/* ---- announce: a short confirmation (Saved, Copied) through a visually hidden live region ---- */
const ann = createStore({ text: '' });
export function announce(msg: string) {
  if (live.get().on) return; // a visible toast is being read already
  ann.set({ text: msg });
  setTimeout(() => {
    if (ann.get().text === msg) ann.set({ text: '' });
  }, 1500);
}
export function Announcer() {
  return (
    <div id="announce" className="visually-hidden" role="status" aria-live="polite">
      {useStore(ann).text}
    </div>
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
      Saved
    </span>
  ) : null;
}

/* ---- confirm (R14): one alert dialog for the page. Hold to confirm (600 ms) only where a caller
   says so: delete chats, uninstall, Forget and Remove actions ---- */
export type ConfirmSpec = { title: string; ok: string; body?: ReactNode; run: () => unknown; hold?: boolean };
const cf = createStore({ spec: null as ConfirmSpec | null });
export const confirmDialog = (spec: ConfirmSpec) => cf.set({ spec });
export const closeConfirm = () => cf.set({ spec: null });
export const HOLD_MS = 600;

function HoldButton({ label, done }: { label: string; done: () => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const run = useRef({ raf: 0, fire: 0, t0: 0 });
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
      className="btn btn-primary hold"
      aria-describedby="hold-hint"
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        start();
      }}
      onPointerUp={stop}
      onPointerCancel={stop}
      onKeyDown={(e) => {
        if (!key(e)) return;
        e.preventDefault();
        if (!e.repeat) start();
      }}
      onKeyUp={(e) => key(e) && stop()}
      onBlur={stop}
      onClick={(e) => e.preventDefault()} // only a completed hold acts
    >
      <span className="hold-fill" aria-hidden="true" />
      <span className="hold-label">{label}</span>
    </button>
  );
}

export function ConfirmHost() {
  const spec = useStore(cf).spec;
  const gone = useStore(app).gone;
  const last = useRef<ConfirmSpec | null>(null);
  if (spec) last.current = spec; // the text stays while the dialog fades out
  useEffect(() => {
    if (gone) closeConfirm(); // gone() closes any open dialog
  }, [gone]);
  const s = last.current;
  return (
    <AlertDialog.Root open={!!spec} onOpenChange={(o) => !o && closeConfirm()}>
      <AlertDialog.Portal>
        <AlertDialog.Backdrop className="scrim" />
        <AlertDialog.Popup className="dialog" aria-modal="true" initialFocus={() => document.getElementById(s?.hold ? 'confirm-no' : 'confirm-ok')}>
          {s && (
            <>
              <AlertDialog.Title className="dialog-title">{s.title}</AlertDialog.Title>
              <AlertDialog.Description render={<div />} className="dialog-body">
                {s.body}
              </AlertDialog.Description>
              <div className="dialog-actions">
                {s.hold && <span id="hold-hint" className="hold-hint">Press and hold</span>}
                <AlertDialog.Close id="confirm-no" className="btn btn-secondary">
                  Cancel
                </AlertDialog.Close>
                {s.hold ? (
                  <HoldButton label={s.ok} done={() => { closeConfirm(); s.run(); }} />
                ) : (
                  <Button id="confirm-ok" variant="primary" onClick={() => { closeConfirm(); s.run(); }}>
                    {s.ok}
                  </Button>
                )}
              </div>
            </>
          )}
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
