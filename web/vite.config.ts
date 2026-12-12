import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

// The build is committed (src/keepfold/assets/web) and served by the app under its strict CSP
// (no unsafe-inline), so: fixed file names (the server cache-busts with ?t=<key>), no inline
// script or style, no data: assets (fonts are files under fonts/), no preload polyfill.
export default defineConfig({
  base: './',
  plugins: [
    react(),
    tailwindcss(),
    {
      // the server swaps {{T}} for the page's key, as it does on /manage
      name: 'keepfold-cache-bust',
      transformIndexHtml: {
        order: 'post',
        handler: (html: string) => html.replace(/((?:src|href)="\.\/(?:next|capture-next)\.(?:js|css))"/g, '$1?t={{T}}"'),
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
      // the second entry: Quick capture (vanilla TypeScript, its own page; it shares next.css)
      input: { next: 'index.html', capture: 'capture.html' },
      output: {
        entryFileNames: (chunk) => (chunk.name === 'capture' ? 'capture-next.js' : 'next.js'),
        chunkFileNames: 'next-[name].js',
        // the one stylesheet is next.css; the Anek fonts are content-hashed under fonts/
        assetFileNames: (info) => (info.names?.some((n) => n.endsWith('.css')) ? 'next.css' : 'fonts/[name]-[hash][extname]'),
      },
    },
  },
});
