import { Check, Copy } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Btn } from '../../kit';
import Tip from '../../Tip';
import { copyText } from '../copy';

// A copy button whose icon crossfades to a check for 1.5 s (160 ms, the icon token; none under reduced motion).
export default function CopyBtn({ text, label, title, children }: { text: string; label?: string; title?: string; children: ReactNode }) {
  const [done, setDone] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  return (
    <Tip label={title ?? text} side="top"><Btn sm className="rd-btn" aria-label={label}
      onClick={async () => {
        if (!(await copyText(text))) return;
        setDone(true);
        clearTimeout(t.current);
        t.current = window.setTimeout(() => setDone(false), 1500);
      }}>
      <span className="ic-swap" aria-hidden="true">
        <Copy size={16} strokeWidth={1.75} data-on={!done || undefined} />
        <Check size={16} strokeWidth={1.75} data-on={done || undefined} />
      </span>
      {children}
    </Btn></Tip>
  );
}
