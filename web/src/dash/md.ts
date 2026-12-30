import { createElement, type ReactNode } from 'react';

// The one Markdown path of the new UI: an exact port of the old dashboard script's `INLINE`/`inline()` and
// `md()` (the old renderer, DOM nodes only). It makes React elements, never HTML strings, and
// every note-derived string is a text child. Allowed output: p, h4-h6, pre, code, hr, blockquote,
// table (thead, tbody, tr, th, td, in a div.md-table), ul, ol, li, strong, em, span.wl-missing and
// the wikilink button. Images give nothing; `[label](url)` keeps the label; no href, no src, no
// event attribute is ever made. Its output is pinned by tests/test_web_md.py (the table-driven
// cases, a hostile corpus and a speed check).

type MdPage = { title: string };
export type MdOptions = {
  resolve?: (id: string) => MdPage | null;  // a [[id]] that gives a page is a button; null is plain text
  onOpen?: (id: string) => void;
  self?: string;  // the page being drawn: a link to itself is plain text, not a button that does nothing
};

// a small tree first (a list item takes more text from later lines), React elements at the end
type N = string | { t: string; c?: string; k: N[]; ml?: number; wl?: string };
const node = (t: string, c?: string, text?: string): Exclude<N, string> => ({ t, c, k: text ? [text] : [] });

const INLINE = new RegExp(['(`+)([\\s\\S]*?)\\1', '!\\[[^\\]]*\\]\\([^)]*\\)',
  '\\[\\[([^\\]|#]+)(?:#[^\\]|]*)?(?:\\|([^\\]]*))?\\]\\]', '\\[([^\\]]*)\\]\\([^)]*\\)',
  '\\*\\*(.+?)\\*\\*', '(?<!\\w)__(.+?)__(?!\\w)', '\\*(.+?)\\*', '(?<!\\w)_(.+?)_(?!\\w)'].join('|'), 'g');

function inline(text: string, into: N[], opts: MdOptions): N[] {
  let i = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > i) into.push(text.slice(i, m.index));
    i = m.index + m[0].length;
    if (m[1]) into.push(node('code', undefined, m[2]));
    else if (m[3]) {
      const id = m[3].trim(), page = opts.resolve?.(id) ?? null;
      if (!page) into.push(node('span', 'wl-missing', (m[4] || id).trim()));
      else if (id === opts.self) into.push(node('span', undefined, (m[4] || page.title).trim()));
      else into.push({ t: 'button', c: 'wl', k: [(m[4] || page.title).trim()], wl: id });
    } else if (m[5] != null) inline(m[5], into, opts);
    else if (m[6] || m[7]) {
      const s = node('strong');
      into.push(s);
      inline(m[6] || m[7], s.k, opts);
    } else if (m[8] || m[9]) {
      const e = node('em');
      into.push(e);
      inline(m[8] || m[9], e.k, opts);
    }
  }
  if (i < text.length) into.push(text.slice(i));
  return into;
}

// an escaped pipe (\|) is text inside a cell, not a border
const cells = (l: string) => l.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/)
  .map((c) => c.trim().replace(/\\\|/g, '|'));

const QUOTE_DEPTH = 20;  // deeper quotes render as text: untrusted nesting must not blow the stack

function block(src: string, depth: number, opts: MdOptions): N[] {
  const out: N[] = [];
  const lines = src.replace(/\r\n?/g, '\n').split('\n');
  let para: string[] = [];
  let list: Exclude<N, string> | null = null;
  const of = (t: string, text: string) => {
    const n = node(t);
    inline(text, n.k, opts);
    return n;
  };
  const flush = () => {
    if (para.length) out.push(of('p', para.join(' ')));
    para = [];
    list = null;
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let m: RegExpExecArray | null;
    if ((m = /^\s*(```+|~~~+)/.exec(line))) {
      flush();
      const code: string[] = [];
      while (++i < lines.length && !lines[i].trim().startsWith(m[1])) code.push(lines[i]);
      const pre = node('pre');
      pre.k.push(node('code', undefined, code.join('\n')));
      out.push(pre);
    } else if (!line.trim()) flush();
    else if ((m = /^(#{1,6})\s+(.*?)\s*#*$/.exec(line))) {
      flush();
      const h = node('h' + Math.min(6, m[1].length + 3), 'md-h' + m[1].length);
      inline(m[2], h.k, opts);
      out.push(h);
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); out.push(node('hr')); }
    else if (line.startsWith('>')) {
      flush();
      const q: string[] = [];
      for (; i < lines.length && lines[i].startsWith('>'); i++) q.push(lines[i].replace(/^>\s?/, ''));
      i--;
      const bq = node('blockquote');
      if (depth < QUOTE_DEPTH) bq.k.push(...block(q.join('\n'), depth + 1, opts));
      else bq.k.push(node('p', undefined, q.join('\n')));
      out.push(bq);
    } else if (line.trim().startsWith('|') && /^\s*\|?[\s:|-]*-[\s:|-]*$/.test(lines[i + 1] || '')) {
      flush();
      const tr = node('tr'), thead = node('thead'), tbody = node('tbody'), table = node('table');
      for (const c of cells(line)) tr.k.push(of('th', c));
      thead.k.push(tr);
      for (i += 2; i < lines.length && lines[i].trim().startsWith('|'); i++) {
        const r = node('tr');
        for (const c of cells(lines[i])) r.k.push(of('td', c));
        tbody.k.push(r);
      }
      i--;
      table.k.push(thead, tbody);
      out.push({ t: 'div', c: 'md-table', k: [table] });
    } else if ((m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line))) {
      if (para.length) flush();
      const tag = /\d/.test(m[2]) ? 'ol' : 'ul';
      if (!list || list.t !== tag) { list = node(tag); out.push(list); }
      const li = node('li');
      const indent = Math.floor(m[1].replace(/\t/g, '  ').length / 2);
      if (indent) li.ml = 16 * indent;
      let t = m[3];
      const box = /^\[([ xX])\]\s+/.exec(t);
      if (box) { li.k.push(box[1] === ' ' ? '☐ ' : '☑ '); t = t.slice(box[0].length); }
      inline(t, li.k, opts);
      list.k.push(li);
    } else if (list && /^\s+\S/.test(line)) inline(' ' + line.trim(), (list.k[list.k.length - 1] as Exclude<N, string>).k, opts);
    else { list = null; para.push(line.trim()); }
  }
  flush();
  // a heading with nothing under it (the end, or a heading as high) says nothing: leave it out
  const level = (n: N | undefined) => (typeof n === 'object' && /^md-h\d$/.test(n.c ?? "") ? Number(n.c!.slice(4)) : 0);
  return out.filter((n, i) => !level(n) || (out[i + 1] && (!level(out[i + 1]) || level(out[i + 1]) > level(n))));
}

function toReact(n: N, key: number, opts: MdOptions): ReactNode {
  if (typeof n === 'string') return n;
  const props: Record<string, unknown> = { key };
  if (n.c) props.className = n.c;
  if (n.ml) props.style = { marginLeft: n.ml + 'px' };
  if (n.t === 'button') {
    props.type = 'button';
    props.onClick = () => opts.onOpen?.(n.wl!);
  }
  return createElement(n.t, props, ...n.k.map((c, i) => toReact(c, i, opts)));
}

// Markdown to React nodes. Never HTML: every string is a text child.
export function md(src: string, opts: MdOptions = {}): ReactNode[] {
  return block(src, 0, opts).map((n, i) => toReact(n, i, opts));
}

// One line of Markdown as inline nodes only (a property value, a backlink's line): the same inline() as md().
export function mdInline(src: string, opts: MdOptions = {}): ReactNode[] {
  return inline(src, [], opts).map((n, i) => toReact(n, i, opts));
}
