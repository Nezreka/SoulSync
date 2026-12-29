#!/usr/bin/env node
/**
 * first-load byte budget. run after `npm run build`:
 *
 *   node scripts/bundle-budget.mjs            # check (ci)
 *   node scripts/bundle-budget.mjs --update   # write today's sizes as the budget
 *
 * counts what a cold load of any page downloads before it can draw: the
 * react entry and every chunk it imports statically (what index.html
 * modulepreloads), its css, the shell bundle, and every classic script and
 * stylesheet index.html links. every other page is a file of its own and
 * comes when it's opened, so a page's code that shows up here is imported by
 * something every page has: a type, a key or a helper belongs in a file of
 * its own then. gzip sizes, the way the server sends them.
 *
 * only the total is budgeted, with 5% slack: code moving between the
 * buckets (the classic scripts into the react entry, page by page) is not
 * growth. past the slack, either make it smaller (lazy-load what isn't
 * needed for the first paint) or, when the growth is worth it, raise the
 * budget with --update and say why in the commit. the buckets are printed
 * to show where it grew.
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const webui = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dist = resolve(webui, 'static/dist');
const budgetPath = resolve(webui, 'bundle-budget.json');
const SLACK = 1.05;

const manifestPath = resolve(dist, '.vite/manifest.json');
if (!existsSync(manifestPath)) {
  console.error('bundle-budget: no build at static/dist; run `npm run build` first.');
  process.exit(1);
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));

// the server sends the build's copy without comments (scripts/small-static.mjs)
const small = (name) => {
  const copy = resolve(dist, 'small', name);
  return existsSync(copy) ? copy : resolve(webui, 'static', name);
};

const gz = (file) => gzipSync(readFileSync(file), { level: 6 }).length;

function entryFiles(key, seen = new Set()) {
  if (seen.has(key) || !manifest[key]) return [];
  seen.add(key);
  const meta = manifest[key];
  return [meta.file, ...(meta.imports ?? []).flatMap((child) => entryFiles(child, seen))];
}

const entry = manifest['src/app/main.tsx'];
if (!entry) {
  console.error('bundle-budget: the manifest has no src/app/main.tsx entry.');
  process.exit(1);
}

// the shared link's page and the apps' screensaver are not the app: a shared
// chunk that holds a bit of main.tsx's own would start all of it there (chunks.ts)
for (const alone of ['src/share/main.tsx', 'src/screensaver-embed/main.tsx', 'src/mini/main.tsx']) {
  if (manifest[alone] && !entryFiles(alone).includes(entry.file)) continue;
  console.error(`bundle-budget: ${alone} brings the whole app along. see webui/chunks.ts.`);
  process.exit(1);
}

const index = readFileSync(resolve(webui, 'index.html'), 'utf8');
const linked = (re) =>
  [...index.matchAll(re)]
    .map((m) => m[1])
    .filter((f) => !f.startsWith('dist/'))
    .map(small);
const classicScripts = linked(/<script src="\{\{ url_for\('static', filename='([^']+)'/g);
const legacyCss = linked(
  /<link rel="stylesheet" href="\{\{ url_for\('static', filename='([^']+)'/g,
);

const start = new Set(entryFiles('src/app/main.tsx'));
const entryCss = [
  ...new Set(
    Object.values(manifest)
      .filter((meta) => start.has(meta.file))
      .flatMap((meta) => meta.css ?? []),
  ),
];

const sum = (files) => files.reduce((n, f) => n + gz(f), 0);
const measured = {
  'entry js (gzip)': sum(entryFiles('src/app/main.tsx').map((f) => resolve(dist, f))),
  'entry css (gzip)': sum(entryCss.map((f) => resolve(dist, f))),
  'shell.js (gzip)': gz(resolve(dist, 'shell.js')),
  'classic scripts in index.html (gzip)': sum(classicScripts),
  'stylesheets in index.html (gzip)': sum(legacyCss),
};
measured['first load total (gzip)'] = Object.values(measured).reduce((a, b) => a + b, 0);

const kb = (n) => `${(n / 1024).toFixed(1)} KB`;
const TOTAL = 'first load total (gzip)';

for (const [name, n] of Object.entries(measured)) console.log(`${name}: ${kb(n)}`);

if (process.argv.includes('--update')) {
  writeFileSync(budgetPath, `${JSON.stringify({ [TOTAL]: measured[TOTAL] }, null, 2)}\n`);
  console.log(`bundle-budget: wrote ${budgetPath}`);
  process.exit(0);
}

const limit = existsSync(budgetPath)
  ? JSON.parse(readFileSync(budgetPath, 'utf8'))[TOTAL]
  : undefined;
if (limit === undefined) {
  console.error('bundle-budget: no budget yet; run with --update.');
  process.exit(1);
}
const over = measured[TOTAL] > limit * SLACK;
console.log(
  `${over ? 'OVER' : 'ok'}: ${kb(measured[TOTAL])} of ${kb(limit)} (+${Math.round((SLACK - 1) * 100)}%)`,
);
if (over) {
  console.error(
    'bundle-budget: the first load grew. lazy-load what the first paint does not need, ' +
      'or raise the budget with `node scripts/bundle-budget.mjs --update` and say why.',
  );
  process.exit(1);
}
