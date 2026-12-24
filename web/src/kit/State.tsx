import { t } from '../i18n';

const WORDS = { ok: t('Ready'), warn: t('Check'), off: t('Off'), bad: t('Failed') } as const;

/** A state as a shape and a word, in ink: filled (ok), half (check), empty (off), crossed (failed). Never colour alone. */
export default function State({ s, word, hint }: { s: keyof typeof WORDS; word?: string; hint?: string }) {
  return (
    <span className="k-state" data-s={s} title={hint}>
      <svg width="14" height="14" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
        <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
        {s === 'ok' && <circle cx="6" cy="6" r="2.8" fill="currentColor" />}
        {s === 'warn' && <path d="M6 1.5a4.5 4.5 0 0 1 0 9Z" fill="currentColor" />}
        {s === 'bad' && <path d="M4.2 4.2l3.6 3.6M7.8 4.2L4.2 7.8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />}
      </svg>
      {word ?? WORDS[s]}
    </span>
  );
}
