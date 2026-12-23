import { useRef, type Ref } from 'react';
import { Icon, Kbd, PlusGlyph, UpGlyph } from '../kit';
import { t, tr } from '../i18n';

type Props = {
  placeholder: string;
  /** show the typing hint at the right (KeyHint) */
  hint?: boolean;
  /** Enter, or the send button. Return false to keep the text. */
  onAsk?: (text: string) => void | boolean | Promise<void | boolean>;
  /** Ctrl or Meta Enter, or the plus button. Return false to keep the text. */
  onKeep?: (text: string) => void | boolean | Promise<void | boolean>;
  inputRef?: Ref<HTMLInputElement>;
};

/** The one typing hint of the composers: Enter and its second key as keycaps. The Home dock's words are the default; Chat passes shift. */
export function KeyHint({ shift }: { shift?: boolean }) {
  const key = (k: string) => <Kbd>{k}</Kbd>;
  const mac = typeof navigator !== 'undefined' && navigator.platform.startsWith('Mac'); // the handler takes Meta there, so the hint shows the Command key
  return (
    <span className="ks-hint">
      {shift ? tr('{enter} sends, {shift}+{enter} for a new line', { enter: key(t('Enter')), shift: key(t('Shift')) }) : tr('{enter} asks, {ctrl}+{enter} keeps', { enter: key(t('Enter')), ctrl: key(mac ? '⌘' : t('Ctrl')) })}
    </span>
  );
}

/** The composer: a glass frame (700 x 62) at the bottom centre, hidden under 768 px. Pages wire the two actions.
 *  `data-dock` lets the mascot listen while someone types (reactions.ts). */
export default function Dock({ placeholder, hint, onAsk, onKeep, inputRef }: Props) {
  const own = useRef<HTMLInputElement>(null);
  const field = (n: HTMLInputElement | null) => {
    own.current = n;
    if (typeof inputRef === 'function') inputRef(n);
    else if (inputRef) inputRef.current = n;
  };
  const run = async (fn: Props['onAsk']) => {
    const el = own.current;
    const text = el?.value.trim() ?? '';
    if (!el || !text || !fn) return;
    if ((await fn(text)) !== false) el.value = '';
  };
  return (
    <div className="ks-dock k-glass" data-dock="">
      <button type="button" className="ks-plus" aria-label={t('Keep this')} data-sound="keep" disabled={!onKeep} onClick={() => void run(onKeep)}><Icon icon={PlusGlyph} size={20} /></button>
      <input
        ref={field} className="ks-dock-input" type="text" autoComplete="off" placeholder={placeholder} aria-label={placeholder}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.key !== 'Enter') return;
          e.preventDefault();
          void run(e.ctrlKey || e.metaKey ? onKeep : onAsk);
        }}
      />
      {hint && <KeyHint />}
      <button type="button" className="ks-send" aria-label={t('Ask')} disabled={!onAsk} onClick={() => void run(onAsk)}><Icon icon={UpGlyph} size={20} /></button>
    </div>
  );
}
