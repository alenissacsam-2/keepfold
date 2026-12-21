import { useEffect, useState } from 'react';
import { fmt, meta, t } from '../i18n';

/** Morning 05:00-11:59, afternoon 12:00-16:59, evening 17:00-21:59, night 22:00-04:59: the local clock only, never the sky or the theme. */
export type DayPart = 'morning' | 'afternoon' | 'evening' | 'night';
export const dayPart = (now: Date): DayPart => {
  const h = now.getHours();
  return h >= 5 && h < 12 ? 'morning' : h >= 12 && h < 17 ? 'afternoon' : h >= 17 && h < 22 ? 'evening' : 'night';
};

/** "Good morning, Asha": the greeting follows the clock (a late night greets with the evening's words: "Good night" is a goodbye). */
export function greeting(name: string, now: Date = new Date()): string {
  const part = dayPart(now);
  const g = part === 'morning' ? t('Good morning') : part === 'afternoon' ? t('Good afternoon') : t('Good evening');
  return name ? t('{greeting}, {name}', { greeting: g, name }) : g;
}

/** "Monday, 11:21 AM": the weekday and the clock (English shows AM/PM, other languages their own habit); the weekday alone on a phone, where the line is short. */
export function dateLine(now: Date, clock = true): string {
  const weekday = fmt.date(now, { weekday: 'long' });
  if (!clock) return weekday;
  const en = meta().code === 'en';
  const at = fmt.date(now, { hour: 'numeric', minute: '2-digit', ...(en ? { hour12: true } : {}) });
  const time = en ? at.toUpperCase() : at; // en-GB writes "pm"; the line shows "PM"
  return t('{weekday}, {time}', { weekday, time });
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
