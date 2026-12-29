import { t } from '../i18n';
import type { Egress } from '../state';
import type { ChatData, Settings } from './state';

/* What Chat claims about privacy, each line backed by the setting or the egress record it reads. The egress rows are the
   ones the "What can leave this computer" dialog shows (GET /api/egress). */

const andList = (xs: string[]): string => new Intl.ListFormat(document.documentElement.lang || undefined, { type: 'conjunction' }).format(xs);
const up = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The model pill: the local model, or the plain fact that it is missing. */
export function modelPill(d: ChatData): string {
  if (d.missing?.includes('llm')) return t('No local model yet');
  return t('Local model, on this computer');
}

/** The sources pill: what Chat searches, from the Chat settings. Null until the settings have loaded. */
export function sourcesPill(s: Settings | null | undefined): string | null {
  if (!s) return null;
  const on = [
    s.sources.notes && t('notes'), s.sources.chats && t('saved chats'), s.sources.browsing && t('browsing'), s.sources.private && t('private items'),
  ].filter(Boolean) as string[];
  return on.length ? up(andList(on)) : t('No sources on');
}

/** True only when the egress record is known and no automatic call ran since `since` (ms). Loopback (the local model) never counts. */
export function noEgress(e: Egress | null | undefined, since: number): boolean {
  if (!e || !Array.isArray(e.rows)) return false;
  const from = Math.floor(since / 1000) * 1000; // last_run has whole seconds
  return e.rows.every((r) => r.loopback || !(r.last_run && Date.parse(r.last_run) >= from));
}
