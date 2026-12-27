import { useRef, useState, type Ref } from 'react';
import { Icon, Kbd, PlusGlyph, UpGlyph } from '../kit';
import { t, tr } from '../i18n';
import Tip from '../Tip';

type Props = {
  placeholder: string;
  /** show the typing hint at the right (KeyHint) */
  hint?: boolean | 'copies';
  /** the Home dock: a box holding a web address says that Ctrl+Enter fetches it (the keep action) */
  urlHint?: boolean;
  /** Enter, or the send button. Return false to keep the text. */
  onAsk?: (text: string) => void | boolean | Promise<void | boolean>;
  /** Ctrl or Meta Enter, or the plus button. Return false to keep the text. */
  onKeep?: (text: string) => void | boolean | Promise<void | boolean>;
  inputRef?: Ref<HTMLInputElement>;
};

// Ctrl, or Command on a Mac (the handler takes Meta there)
export const mod = () => (typeof navigator !== 'undefined' && navigator.platform.startsWith('Mac') ? '⌘' : t('Ctrl'));

/** The one typing hint of the composers: Enter and its second key as keycaps. The Home dock's words are the default; Chat passes shift. */
export function KeyHint({ shift, copies, address }: { shift?: boolean; copies?: boolean; address?: boolean }) {
  const key = (k: string) => <Kbd>{k}</Kbd>;
  return (
    <span className="ks-hint">
      {address ? tr('{ctrl}+{enter} fetches this page', { enter: key(t('Enter')), ctrl: key(mod()) }) : copies ? tr('{enter} copies a prompt, {ctrl}+{enter} keeps', { enter: key(t('Enter')), ctrl: key(mod()) }) : shift ? tr('{enter} sends, {shift}+{enter} for a new line', { enter: key(t('Enter')), shift: key(t('Shift')) }) : tr('{enter} asks, {ctrl}+{enter} keeps', { enter: key(t('Enter')), ctrl: key(mod()) })}
    </span>
  );
}

/** The composer: a glass frame (700 x 62) at the bottom centre, hidden under 768 px. Pages wire the two actions.
 *  `data-dock` lets the mascot listen while someone types (reactions.ts). */
export default function Dock({ placeholder, hint, urlHint, onAsk, onKeep, inputRef }: Props) {
  const own = useRef<HTMLInputElement>(null);
  const [address, setAddress] = useState(false); // the box holds a web address (urlHint only)
  const field = (n: HTMLInputElement | null) => {
    own.current = n;
    if (typeof inputRef === 'function') inputRef(n);
    else if (inputRef) inputRef.current = n;
  };
  const run = async (fn: Props['onAsk']) => {
    const el = own.current;
    const text = el?.value.trim() ?? '';
    if (!el || !text || !fn) return;
    if ((await fn(text)) !== false) {
      el.value = '';
      setAddress(false);
    }
  };
  const keepLabel = t('Keep this, {key}+Enter', { key: mod() });
  return (
    <div className="ks-dock k-glass" data-dock="">
      {/* the one fork of the product, ask or keep: the plus names its key, for the widths where the hint is hidden */}
      <Tip label={keepLabel} side="top">
        <button type="button" className="ks-plus" aria-label={keepLabel} data-sound="keep" disabled={!onKeep} onClick={() => void run(onKeep)}><Icon icon={PlusGlyph} size={20} /></button>
      </Tip>
      <input
        ref={field} className="ks-dock-input" type="text" autoComplete="off" placeholder={placeholder} aria-label={placeholder}
        onChange={(e) => setAddress(!!urlHint && /^https?:\/\/\S+$/i.test(e.currentTarget.value.trim()))}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.key !== 'Enter') return;
          e.preventDefault();
          void run(e.ctrlKey || e.metaKey ? onKeep : onAsk);
        }}
      />
      {hint && <KeyHint copies={hint === 'copies'} address={address} />}
      <button type="button" className="ks-send" aria-label={t('Ask')} disabled={!onAsk} onClick={() => void run(onAsk)}><Icon icon={UpGlyph} size={20} /></button>
    </div>
  );
}
