import { useEffect } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { md } from './md';

// Strict DOM to text: tag, every attribute (sorted), children; adjacent text merged, empty text gone.
// The tests run the old dashboard.js md() and this port through this one function and compare.
function norm(n: Node, inner = false): string {
  if (n.nodeType === Node.TEXT_NODE) return JSON.stringify(n.textContent);
  if (n.nodeType !== Node.ELEMENT_NODE && n.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return '?' + n.nodeType;
  const parts: string[] = [];
  let text = '';
  for (const c of n.childNodes) {
    if (c.nodeType === Node.TEXT_NODE) { text += c.textContent; continue; }
    if (text) parts.push(JSON.stringify(text));
    text = '';
    parts.push(norm(c));
  }
  if (text) parts.push(JSON.stringify(text));
  if (inner || n.nodeType === Node.DOCUMENT_FRAGMENT_NODE) return parts.join('');
  const e = n as Element;
  const attrs = [...e.attributes].map((a) => ` ${a.name}=${JSON.stringify(a.value)}`).sort().join('');
  return `<${e.localName}${attrs}>${parts.join('')}</${e.localName}>`;
}

const PAGES = new Map([['a', { title: 'Alpha' }], ['b-c', { title: 'B C' }], ['x y', { title: 'Spaced' }]]);
const opened: string[] = [];
const resolve = (id: string) => PAGES.get(id) ?? null;
const onOpen = (id: string) => { opened.push(id); };

// Render one note through md() into a detached tree; returns the normalized DOM and the tree.
function render(src: string): { root: HTMLElement; text: string } {
  const root = document.createElement('div');
  const r = createRoot(root);
  flushSync(() => r.render(<>{md(src, { resolve, onOpen })}</>));
  return { root, text: norm(root, true) };
}

// #md is the md() port's story page (no key, no fetch, nothing visible): the test driver calls
// window.__mdStory over CDP. The global exists only while this page is mounted.
export default function MdStory() {
  useEffect(() => {
    const api = {
      opened,
      norm,
      pages: [...PAGES.keys()],
      render: (src: string) => render(src).text,
      // the normalized DOM of each case, and how long md() plus the React commit took
      run: (cases: string[]) => cases.map((c) => render(c).text),
      time: (src: string) => {
        const t0 = performance.now();
        const { root } = render(src);
        return { ms: performance.now() - t0, elements: root.getElementsByTagName('*').length };
      },
      // click the first wikilink button of a note; the id onOpen got, or null
      click: (src: string) => {
        opened.length = 0;
        render(src).root.querySelector('button')?.click();
        return opened.slice();
      },
      // every element name, every attribute name, and the attribute names that could load or run something
      audit: (src: string) => {
        const { root } = render(src);
        const tags = new Set<string>(), attrs = new Set<string>();
        for (const e of root.getElementsByTagName('*')) {
          tags.add(e.localName);
          for (const a of e.attributes) attrs.add(a.name);
        }
        return { tags: [...tags].sort(), attrs: [...attrs].sort() };
      },
    };
    (window as unknown as { __mdStory?: typeof api }).__mdStory = api;
    return () => { delete (window as unknown as { __mdStory?: typeof api }).__mdStory; };
  }, []);
  return null;
}
