import { t } from './i18n';
import { Check } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import Button from './Button';
import { announce, toast } from './feedback';

/** Copy: the label turns to a check and "Copied" for 1.5 s (announced). A failure runs `fail` (a
    function, e.g. to show the text selected) or toasts it as an error. onDone runs after a copy that worked. */
export default function CopyButton({ text, label = t('Copy'), variant = 'secondary', fail = t('Copy failed.'), onDone }: {
  text: () => string | Promise<string>; label?: string; variant?: 'primary' | 'secondary' | 'quiet'; fail?: string | (() => void); onDone?: () => void;
}) {
  const [done, setDone] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  return (
    <Button
      variant={variant}
      onClick={() => Promise.resolve().then(text).then((s) => navigator.clipboard.writeText(s)).then(
        () => {
          announce(t('Copied'));
          onDone?.();
          setDone(true);
          clearTimeout(timer.current);
          timer.current = window.setTimeout(() => setDone(false), 1500);
        },
        () => (typeof fail === 'function' ? fail() : toast.error(fail)),
      )}
    >
      {done ? <><Check size={16} strokeWidth={1.75} aria-hidden="true" />{t('Copied')}</> : label}
    </Button>
  );
}
