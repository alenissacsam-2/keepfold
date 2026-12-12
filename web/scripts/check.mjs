// Fails when the committed build (../src/keepfold/assets/web) differs from a fresh one, byte for
// byte. Builds into a scratch folder (inside node_modules, ignored), so the committed files are never touched.
import { readFileSync, readdirSync, rmSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { build } from 'vite';

const committed = fileURLToPath(new URL('../../src/keepfold/assets/web/', import.meta.url));
const scratch = fileURLToPath(new URL('../node_modules/.kf-check/', import.meta.url));
try {
  // the app, then the dashboard into the same folder (`vite build` then `vite build --mode dash`)
  await build({ logLevel: 'warn', build: { outDir: scratch, emptyOutDir: true } });
  await build({ logLevel: 'warn', mode: 'dash', build: { outDir: scratch, emptyOutDir: false } });
  // recursive: the fonts/ folder counts; names are relative with / separators
  const names = (d) => readdirSync(d, { recursive: true }).map((n) => n.replaceAll('\\', '/')).filter((n) => statSync(join(d, n)).isFile()).sort();
  const a = names(committed), b = names(scratch);
  let bad = a.join() !== b.join() ? [`file list: committed ${a} vs fresh ${b}`] : [];
  for (const n of a.filter((n) => b.includes(n))) {
    if (!readFileSync(join(committed, n)).equals(readFileSync(join(scratch, n)))) bad.push(`${n} differs`);
  }
  if (bad.length) {
    console.error('The committed web build is stale: ' + bad.join('; ') + '. Run npm run build in web/ and commit.');
    process.exitCode = 1;
  } else console.log('The committed web build is current.');
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
