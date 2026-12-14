import { t } from './i18n';
import type { ReactNode } from 'react';
import Torn from './Torn';

/** A sheet: 4 px radius, an h2 (21.5 px), rows separated by crease lines, the rest shadow. */
export function Board({ title, note, action, id, children }: { title: string; note?: ReactNode; action?: ReactNode; id?: string; children?: ReactNode }) {
  return (
    <section className="board" id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <div className="board-band">
        <h2 id={id ? `${id}-h` : undefined}>{title}</h2>
        {note != null && <span className="board-note">{note}</span>}
        {action}
      </div>
      {children}
    </section>
  );
}

/** One line of a board: a title, a value, a sub line and the actions. */
export function Row({ title, value, sub, actions }: { title: ReactNode; value?: ReactNode; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="brow">
      <div className="brow-t">
        <div className="brow-line">
          <span className="brow-ttl">{title}</span>
          {value != null && value !== '' && <span className="brow-val">{value}</span>}
        </div>
        {sub && <span className="brow-sub">{sub}</span>}
      </div>
      {actions && <div className="brow-acts">{actions}</div>}
    </div>
  );
}

// State words stay today's (app.js STATE) with a shape that carries the meaning: filled, half,
// empty, a torn edge. Ink only: never colour alone, never vermilion.
const WORDS = { ok: t('Ready'), warn: t('Check'), off: t('Off'), bad: t('Failed') } as const;
export function State({ s, word }: { s: keyof typeof WORDS; word?: string }) {
  return (
    <span className="state">
      {s === 'bad' ? <Torn /> : (
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
          <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
          {s === 'ok' && <circle cx="6" cy="6" r="2.8" fill="currentColor" />}
          {s === 'warn' && <path d="M6 1.5a4.5 4.5 0 0 1 0 9Z" fill="currentColor" />}
        </svg>
      )}
      {word ?? WORDS[s]}
    </span>
  );
}
