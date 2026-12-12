import { LoaderCircle } from 'lucide-react';
import { useRef, type ButtonHTMLAttributes, type MouseEvent, type ReactNode } from 'react';

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onClick'> & {
  variant?: 'primary' | 'secondary' | 'quiet';
  onClick?: (e: MouseEvent<HTMLButtonElement>) => unknown;
  children: ReactNode;
};

// A click whose handler returns a promise marks the button busy until it settles: aria-busy, a
// LoaderCircle crossfades in, the label stays, a second click is ignored. Never `disabled`: that
// would drop keyboard focus to the page (test_app_js.py's pressable behaviour).
export default function Button({ variant = 'secondary', onClick, children, className, ...rest }: Props) {
  const ref = useRef<HTMLButtonElement>(null);
  return (
    <button
      type="button"
      {...rest}
      ref={ref}
      className={`btn btn-${variant}${className ? ' ' + className : ''}`}
      onClick={(e) => {
        const b = ref.current;
        if (!b || b.getAttribute('aria-busy') === 'true') return;
        const r = onClick?.(e);
        if (!r || typeof (r as Promise<unknown>).then !== 'function') return;
        b.setAttribute('aria-busy', 'true');
        const done = () => b.removeAttribute('aria-busy');
        (r as Promise<unknown>).then(done, done);
      }}
    >
      {children}
      <LoaderCircle className="btn-busy" size={16} strokeWidth={1.75} aria-hidden="true" />
    </button>
  );
}
