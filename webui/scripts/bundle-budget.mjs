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
 * stylesheet index.html links. gzip sizes, the way the server sends them.
 *
 * a number may grow by up to 2% (a fix here and there) before this fails.
 * past that, either make it smaller (lazy-load what isn't needed for the
 * first paint) or, when the growth is worth it, raise the budget with
 * --update and say why in the commit.
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const webui = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dist = resolve(webui, 'static/dist');
const budgetPath = resolve(webui, 'bundle-budget.json');
const SLACK = 1.02;

const manifestPath = resolve(dist, '.vite/manifest.json');
if (!existsSync(manifestPath)) {
  console.error('bundle-budget: no build at static/dist; run `npm run build` first.');
  process.exit(1);
}
const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));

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

const index = readFileSync(resolve(webui, 'index.html'), 'utf8');
const linked = (re) =>
  [...index.matchAll(re)]
    .map((m) => m[1])
    .filter((f) => !f.startsWith('dist/'))
    .map((f) => resolve(webui, 'static', f));
const classicScripts = linked(/<script src="\{\{ url_for\('static', filename='([^']+)'/g);
const legacyCss = linked(
  /<link rel="stylesheet" href="\{\{ url_for\('static', filename='([^']+)'/g,
);

const sum = (files) => files.reduce((n, f) => n + gz(f), 0);
const measured = {
  'entry js (gzip)': sum(entryFiles('src/app/main.tsx').map((f) => resolve(dist, f))),
  'entry css (gzip)': sum((entry.css ?? []).map((f) => resolve(dist, f))),
  'shell.js (gzip)': gz(resolve(dist, 'shell.js')),
  'classic scripts in index.html (gzip)': sum(classicScripts),
  'stylesheets in index.html (gzip)': sum(legacyCss),
};
measured['first load total (gzip)'] = Object.values(measured).reduce((a, b) => a + b, 0);

const kb = (n) => `${(n / 1024).toFixed(1)} KB`;

if (process.argv.includes('--update')) {
  writeFileSync(budgetPath, `${JSON.stringify(measured, null, 2)}\n`);
  for (const [name, n] of Object.entries(measured)) console.log(`${name}: ${kb(n)}`);
  console.log(`bundle-budget: wrote ${budgetPath}`);
  process.exit(0);
}

const budget = existsSync(budgetPath) ? JSON.parse(readFileSync(budgetPath, 'utf8')) : {};
let failed = false;
for (const [name, n] of Object.entries(measured)) {
  const limit = budget[name];
  if (limit === undefined) {
    console.error(`bundle-budget: no budget for "${name}"; run with --update.`);
    failed = true;
    continue;
  }
  const over = n > limit * SLACK;
  if (over) failed = true;
  console.log(`${over ? 'OVER' : 'ok  '}  ${name}: ${kb(n)} (budget ${kb(limit)})`);
}
if (failed) {
  console.error(
    'bundle-budget: the first load grew. lazy-load what the first paint does not need, ' +
      'or raise the budget with `node scripts/bundle-budget.mjs --update` and say why.',
  );
  process.exit(1);
}
