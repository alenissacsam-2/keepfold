import { Check, Copy } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Btn } from '../../kit';
import Tip from '../../Tip';
import { copyText } from '../copy';

// A copy button whose icon crossfades to a check for 1.5 s (160 ms, the icon token; none under reduced motion). With no children it is an
// icon button (the same 40 px one as the sheet's close) named by `label`, which its tip shows; with children it is a small labelled button.
export default function CopyBtn({ text, label, title, children }: { text: string; label?: string; title?: string; children?: ReactNode }) {
  const [done, setDone] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  const copy = async () => {
    if (!(await copyText(text))) return;
    setDone(true);
    clearTimeout(t.current);
    t.current = window.setTimeout(() => setDone(false), 1500);
  };
  const icon = (
    <span className="ic-swap" aria-hidden="true">
      <Copy size={16} strokeWidth={1.75} data-on={!done || undefined} />
      <Check size={16} strokeWidth={1.75} data-on={done || undefined} />
    </span>
  );
  return (
    <Tip label={title ?? (children ? text : label ?? text)} side="top">
      {children
        ? <Btn sm className="rd-btn" aria-label={label} onClick={copy}>{icon}{children}</Btn>
        : <button type="button" className="dbtn" aria-label={label} onClick={copy}>{icon}</button>}
    </Tip>
  );
}
