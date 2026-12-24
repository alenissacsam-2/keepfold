import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

// The build is committed (src/keepfold/assets/web) and served by the app under its strict CSP
// (no unsafe-inline), so: fixed file names (the server cache-busts with ?v=<build id>), no inline
// script or style, no data: assets (fonts are files under fonts/), no preload polyfill.
//
// Two builds into the same folder: the live app (index.html: next.js, next.css; `/` and `/manage` both serve it, Home, Brain and Study included) and the
// dashboard snapshot's (dash.html: dash.js, dash.css, `vite build --mode dash`). Each bundle is ONE self-
// contained file, because the dashboard snapshot inlines its script in a single <script> under a
// hash-only CSP: a shared chunk could not be inlined. The hashed fonts are the same files in both.
const DASH = (mode: string) => mode === 'dash';

// Text size (Appearance, prefs.css): every font size written in pixels is scaled by --ts, which <html> sets (1 by default), so one choice reaches the
// text the kit sets in pixels as well as the rem tokens. A plain PostCSS plugin, no package: it rewrites `font-size: 14px` and the size inside a `font` shorthand.
const PX = /(^|\s)(\d*\.?\d+)px(?=\s|\/|$)/;
const scaleText = {
  postcssPlugin: 'keepfold-text-scale',
  Declaration: {
    'font-size'(d: { value: string }) {
      if (!d.value.includes('--ts') && /^\d*\.?\d+px$/.test(d.value)) d.value = `calc(${d.value} * var(--ts, 1))`;
    },
    font(d: { value: string }) {
      if (!d.value.includes('--ts') && PX.test(d.value)) d.value = d.value.replace(PX, (_m, pre, n) => `${pre}calc(${n}px * var(--ts, 1))`);
    },
  },
};

export default defineConfig(({ mode }) => ({
  base: './',
  // the live page holds the dashboard's palette too (cmdk): its Radix Dialog drags in a style-element injector, dead code (the palette is never a Command.Dialog) that the
  // app's strict CSP would still have to be able to ignore. The live bundle gets an empty RemoveScroll, so it keeps its one createElement(`style`), React's own hoist.
  resolve: DASH(mode) ? {} : { alias: { 'react-remove-scroll': fileURLToPath(new URL('./src/dash/noRemoveScroll.ts', import.meta.url)) } },
  css: { postcss: { plugins: [scaleText] } },
  plugins: [
    react(),
    tailwindcss(),
    {
      // the server swaps {{V}} for the build's id (server/web.py build_id), so a cached script is kept across app starts
      name: 'keepfold-cache-bust',
      transformIndexHtml: {
        order: 'post',
        handler: (html: string) => html.replace(/((?:src|href)="\.\/(?:next|dash|capture-next)\.(?:js|css))"/g, '$1?v={{V}}"'),
      },
    },
    {
      // blocking="render" on the entry script: the first paint waits for it, so a page change (/ <-> /manage) keeps the old page on screen
      // until the new one is drawn. Without it Chrome paints the new page's bare sky first, drops the cross-page view transition
      // (shell/tokens.css @view-transition) and logs an InvalidStateError each time. Vite drops the attribute from the source html, so it is added here.
      name: 'keepfold-render-blocking-entry',
      transformIndexHtml: {
        order: 'post',
        handler: (html: string) => html.replace(/<script type="module" crossorigin src="\.\/(next|dash)\.js/g, '<script type="module" blocking="render" crossorigin src="./$1.js'),
      },
    },
  ],
  build: {
    outDir: '../src/keepfold/assets/web',
    emptyOutDir: !DASH(mode), // the dashboard build adds to what the app build wrote
    target: 'es2022',
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
    cssCodeSplit: false,
    sourcemap: false,
    rollupOptions: {
      // the app build has a second entry, Quick capture (vanilla TypeScript, its own page; it shares next.css)
      input: DASH(mode) ? fileURLToPath(new URL('./dash.html', import.meta.url)) : { next: 'index.html', capture: 'capture.html' },
      output: {
        entryFileNames: DASH(mode) ? 'dash.js' : (chunk) => (chunk.name === 'capture' ? 'capture-next.js' : 'next.js'),
        // the app and quick capture share one chunk (i18n + React), so it gets one fixed name the server lists
        chunkFileNames: DASH(mode) ? 'dash-[name].js' : (c) => (c.moduleIds.some((id) => /[\\/]i18n\.ts$/.test(id)) ? 'next-shared.js' : 'next-[name].js'),
        // the one stylesheet is next.css (dash.css); the Anek fonts are content-hashed under fonts/
        assetFileNames: (info) => (info.names?.some((n) => n.endsWith('.css')) ? (DASH(mode) ? 'dash.css' : 'next.css') : 'fonts/[name]-[hash][extname]'),
      },
    },
  },
}));
