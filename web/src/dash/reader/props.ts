import { t } from '../../i18n';
import { fmtDay } from '../home/model';
import { kindWord } from '../search';
import type { Page } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The reader's Properties block in a learner's words. A page's front matter holds machine keys (kind, resource_type, covers);
// the block shows Type, Status and Date, any key of the learner's own as written, and tucks the machine keys under Details.

/** "Chat" for a saved chat, else the kind in words. */
export const typeWord = (p: Page): string => (p.id.startsWith('chat-') ? t('Chat') : kindWord(String(p.kind)));

const STATUS: Record<string, string> = { reference: t('Reference'), active: t('Active'), done: t('Done'), archived: t('Archived') };
const MACHINE = /_|^(kind|covers|related|sample)$/; // resource_type, covers, related... say nothing a learner reads
const SHOWN = /^(tags?|links|summary|title)$/i; // the reader already draws these above, as chips, a line and the heading
const filled = (v: any) => ([] as any[]).concat(v).some((x) => x != null && String(x).trim() !== '');

type PropRows = { rows: [string, string][]; own: [string, any][]; details: [string, any][] };

export function propRows(p: Page): PropRows {
  // a path's own slug (`path: photosynthesis-basics`) is an internal key: the sheet heading already names it
  const all = Object.entries((p.props ?? {}) as Record<string, any>).filter(([k, v]) => filled(v) && !SHOWN.test(k) && !(k === 'path' && p.kind === 'track'));
  const get = (k: string) => all.find(([x]) => x === k)?.[1];
  const status = String(get('status') ?? ''), date = String(get('date') ?? '');
  const rows: [string, string][] = [];
  if (get('kind') != null) rows.push([t('Type'), typeWord(p)]);
  if (status) rows.push([t('Status'), STATUS[status.toLowerCase()] ?? status.charAt(0).toUpperCase() + status.slice(1)]);
  if (date) rows.push([t('Date'), /^\d{4}-\d{2}-\d{2}/.test(date) ? `${fmtDay(date)} ${date.slice(0, 4)}` : date]);
  const rest = all.filter(([k]) => !['kind', 'status', 'date'].includes(k));
  return { rows, own: rest.filter(([k]) => !MACHINE.test(k)), details: all.filter(([k]) => MACHINE.test(k)) };
}
