import { ArrowUp, Plus } from 'lucide-react';
import { useRef, type Ref } from 'react';
import { Icon } from '../kit';
import { t } from '../i18n';

type Props = {
  placeholder: string;
  /** the hint at the right: what Enter does and what Ctrl Enter does */
  hint?: string;
  /** Enter, or the send button. Return false to keep the text. */
  onAsk?: (text: string) => void | boolean | Promise<void | boolean>;
  /** Ctrl or Meta Enter, or the plus button. Return false to keep the text. */
  onKeep?: (text: string) => void | boolean | Promise<void | boolean>;
  inputRef?: Ref<HTMLInputElement>;
};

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
      <button type="button" className="ks-plus" aria-label={t('Keep this')} data-sound="keep" disabled={!onKeep} onClick={() => void run(onKeep)}><Icon icon={Plus} size={20} /></button>
      <input
        ref={field} className="ks-dock-input" type="text" autoComplete="off" placeholder={placeholder} aria-label={placeholder}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.key !== 'Enter') return;
          e.preventDefault();
          void run(e.ctrlKey || e.metaKey ? onKeep : onAsk);
        }}
      />
      {hint && <span className="ks-hint">{hint}</span>}
      <button type="button" className="ks-send" aria-label={t('Ask')} disabled={!onAsk} onClick={() => void run(onAsk)}><Icon icon={ArrowUp} size={20} /></button>
    </div>
  );
}
