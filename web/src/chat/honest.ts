import { t } from '../i18n';
import type { Egress } from '../state';
import type { ChatData, Settings } from './state';

/* What Chat claims about privacy, each line backed by the setting or the egress record it reads. The egress rows are the
   ones the "What can leave this computer" dialog shows (GET /api/egress). */

const andList = (xs: string[]): string => new Intl.ListFormat(document.documentElement.lang || undefined, { type: 'conjunction' }).format(xs);
const up = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Cloud processing is on (cloudllm.py, the one automatic call that sends titles to a cloud model). */
export const cloudOn = (e: Egress | null | undefined) => !!e?.rows?.some((r) => r.on === true && !r.loopback && r.module === 'cloudllm.py');

/** The model pill: the local model, or the plain fact that it is missing or that cloud processing is on. */
export function modelPill(d: ChatData, e: Egress | null | undefined): string {
  if (d.missing?.includes('llm')) return t('No local model yet');
  return cloudOn(e) ? t('Local model, plus cloud processing for browsing') : t('Local model, on this computer');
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
