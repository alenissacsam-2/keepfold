import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// The build is committed (src/keepfold/assets/web) and served by the app under its strict CSP
// (no unsafe-inline), so: fixed file names (the server cache-busts with ?t=<key>), no inline
// script or style, no data: assets, no preload polyfill.
export default defineConfig({
  base: './',
  plugins: [
    react(),
    {
      // the server swaps {{T}} for the page's key, as it does on /manage
      name: 'keepfold-cache-bust',
      transformIndexHtml: {
        order: 'post',
        handler: (html: string) => html.replace(/((?:src|href)="\.\/next\.(?:js|css))"/g, '$1?t={{T}}"'),
      },
    },
  ],
  build: {
    outDir: '../src/keepfold/assets/web',
    emptyOutDir: true,
    target: 'es2022',
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
    cssCodeSplit: false,
    sourcemap: false,
    rollupOptions: {
      output: {
        entryFileNames: 'next.js',
        chunkFileNames: 'next-[name].js',
        assetFileNames: 'next[extname]',
      },
    },
  },
});
