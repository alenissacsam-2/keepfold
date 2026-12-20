import { useEffect, useState, useSyncExternalStore } from 'react';
import { meta, t } from '../i18n';
import type { SkyPhase } from '../solar';

// The sky's phase names the part of the day, not the clock: Dawn is the morning, Day the afternoon, Dusk and Night the evening.
const html = document.documentElement;
const phaseNow = (): SkyPhase => (html.dataset.sky as SkyPhase) || 'day';
const watch = (notify: () => void) => {
  const mo = new MutationObserver(notify);
  mo.observe(html, { attributes: true, attributeFilter: ['data-sky'] });
  return () => mo.disconnect();
};
/** The sky phase showing now (solar.ts sets html[data-sky]); redraws when it changes. */
export const useSkyPhase = (): SkyPhase => useSyncExternalStore(watch, phaseNow);

/** "Good morning, Asha": the greeting follows the sky phase. */
export function greeting(name: string, phase: SkyPhase = phaseNow()): string {
  const g = phase === 'dawn' ? t('Good morning') : phase === 'day' ? t('Good afternoon') : t('Good evening');
  return name ? t('{greeting}, {name}', { greeting: g, name }) : g;
}

const pad = (n: number) => String(n).padStart(2, '0');
/** "Saturday evening, 18:42": the weekday, the part of the day from the sky, the clock (left out on a phone, where the line is short). */
export function dateLine(now: Date, phase: SkyPhase, clock = true): string {
  let weekday = '';
  try {
    weekday = new Intl.DateTimeFormat(meta().locale, { weekday: 'long' }).format(now);
  } catch {
    /* an unknown locale: no weekday */
  }
  const time = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const args = { weekday, time };
  if (!clock) return phase === 'dawn' ? t('{weekday} morning', args) : phase === 'day' ? t('{weekday} afternoon', args) : t('{weekday} evening', args);
  return phase === 'dawn' ? t('{weekday} morning, {time}', args) : phase === 'day' ? t('{weekday} afternoon, {time}', args) : t('{weekday} evening, {time}', args);
}

/** The current time, refreshed every `ms` (the page head's clock). */
export function useNow(ms = 30_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}
