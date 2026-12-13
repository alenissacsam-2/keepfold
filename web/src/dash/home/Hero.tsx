import { useLayoutEffect, useRef } from 'react';
import Mascot from '../../Mascot';
import { greeting } from '../Header';

// The one signature: the Home hero's mascot travels into the top bar's logo slot as the page scrolls (scroll.css, over the first 160 px).
// The distance is measured here and written as two CSS variables (CSSOM, so the CSP is untouched); the motion itself is pure CSS.
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
export const longDay = (day: string) => {
  const d = new Date(day + 'T00:00:00Z');
  return isNaN(+d) ? '' : `${DAYS[d.getUTCDay()]}, ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
};

export default function Hero({ name, day }: { name: string; day: string }) {
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const set = () => {
      const slot = document.querySelector('.dash-eyes')?.getBoundingClientRect();
      const r = el.getBoundingClientRect();
      if (!slot) return;
      // where the box rests at scroll 0, and where the slot is: after 160 px of scroll the box has moved up by 160 on its own
      el.style.setProperty('--tx', `${Math.round(slot.left - r.left)}px`);
      el.style.setProperty('--ty', `${Math.round(slot.top - (r.top + scrollY) + 160)}px`);
    };
    set();
    const ro = new ResizeObserver(set);
    ro.observe(document.documentElement);
    ro.observe(el); // the Home panel is hidden on another tab: measure again when it shows
    return () => ro.disconnect();
  }, []);
  return (
    <div className="home-hero">
      <div className="hero-m" ref={box} aria-hidden="true"><Mascot state="wake" size={96} /></div>
      <div className="hero-t">
        <p className="hero-g">{greeting(name)}</p>
        {longDay(day) && <p className="hero-d tabular">{longDay(day)}</p>}
      </div>
    </div>
  );
}
