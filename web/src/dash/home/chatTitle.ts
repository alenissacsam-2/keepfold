// A page's title as Home shows it (plain function: no words, no DOM, so node --test runs it as is).
const GENERIC = /^.+ chat \d{4}-\d{2}-\d{2}$/; // "Gemini CLI chat 2026-12-21": what the importer writes when it found no first line
const MAX = 70;

const flat = (s: string) => s.replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/https?:\/\/\S+/g, '').replace(/[*_`]/g, '').replace(/\s+/g, ' ').trim();
// the first words the learner said in a chat page: the first line of its first `**Me:**` turn that holds a word
const firstSaid = (body: string): string => {
  const at = body.indexOf('**Me:**');
  const lines = at < 0 ? [] : body.slice(at + 7).split('\n').filter((l) => !/^\s*(#|```)/.test(l));
  return lines.map(flat).find((l) => /[\p{L}\p{N}]/u.test(l)) ?? '';
};

/** `s` cut at a word, never mid-word, with an ellipsis. A title the importer already cut (it ends in "…") loses its last, part word. */
export function clip(s: string, max = MAX): string {
  const cut = s.endsWith('…') ? s.slice(0, -1) : s.length > max ? s.slice(0, max - 1) : null;
  if (cut === null) return s;
  const sp = cut.lastIndexOf(' ');
  return (sp > 0 ? cut.slice(0, sp) : cut).replace(/[\s,;:.\-–—]+$/, '') + '…';
}

/** A chat page named only by its app and day gets the learner's first words; any title is cut at a word. `said` is the words the live app's server already found
 *  (a row carries no body there); a snapshot's row has the body, and they are found here. */
export function pageTitle(title: string, body?: string, said?: string): string {
  return clip((GENERIC.test(title) && (said || (body && firstSaid(body)))) || title);
}
