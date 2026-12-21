import { lang, t, tn } from './i18n';

/* A memory receipt's line in the learner's words. The server sends its English sentence (`text`) and the counts behind it
   (`parts`, `imported`); this draws the line from the counts, so it is translated and a chat import reads as one. */
export type Parts = { lines: number; chats: number; pages: number; records: number };
export type Said = { client: string; text: string; parts?: Parts; imported?: boolean };

const what = (p: Parts): string =>
  new Intl.ListFormat(lang(), { type: 'conjunction' }).format([
    p.lines && tn(p.lines, '{n} line about you', '{n} lines about you'),
    p.chats && tn(p.chats, '{n} chat', '{n} chats'),
    p.pages && tn(p.pages, '{n} page', '{n} pages'),
    p.records && tn(p.records, '{n} record', '{n} records'),
  ].filter(Boolean) as string[]);

/** "1 chat imported from Claude", "Claude saved 2 lines about you"; the server's sentence when it sent no counts. */
export function receiptText(r: Said): string {
  if (!r.parts) return r.text;
  const n = what(r.parts);
  if (!r.imported) return t('{client} saved {what}.', { client: r.client, what: n });
  // the app's own import stamps a source, not an app's name: the line names the act
  if (r.client === 'safety_net') return t('{what} saved by the chat safety net.', { what: n });
  if (r.client === 'imported') return t('{what} imported.', { what: n });
  return t('{what} imported from {client}.', { what: n, client: r.client });
}
