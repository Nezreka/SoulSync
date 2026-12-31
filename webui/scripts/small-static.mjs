#!/usr/bin/env node
/**
 * smaller copies of the hand-written scripts and stylesheets in static/, for
 * `npm run build`. comments and white space are half of what a browser
 * downloads of them.
 *
 *   static/style.css -> static/dist/small/style.css, and small.json with the
 *   sum of the file it was made from
 *
 * the address stays /static/style.css: the server sends the copy in its place
 * as long as the sum still fits (core/webui/small_static.py), so an edited
 * file is served as it is until the next build. names stay as they are outside
 * functions: these scripts and the page's onclick="..." call each other by name.
 */
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { transform } from 'lightningcss';
import { minifySync } from 'rolldown/utils';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../static');
const out = join(root, 'dist/small');
// built or packed already
const LEFT_OUT = new Set(['dist', 'vendor', 'screensaver']);
/** a copy that saves less than this isn't worth a file */
const WORTH = 0.95;

function js(name, source) {
  const { code, errors } = minifySync(name, source.toString('utf8'), {
    module: false,
    compress: false,
    mangle: { toplevel: false },
    codegen: { removeWhitespace: true },
  });
  if (errors.length) throw new Error(`${name}: ${errors[0].message ?? errors[0]}`);
  return Buffer.from(code);
}

const css = (name, source) => Buffer.from(transform({ filename: name, code: source, minify: true }).code);

rmSync(out, { recursive: true, force: true });
const sums = {};
let before = 0;
let after = 0;
for (const entry of readdirSync(root, { recursive: true, withFileTypes: true })) {
  if (!entry.isFile()) continue;
  const file = join(entry.parentPath, entry.name);
  const name = file.slice(root.length + 1).replaceAll('\\', '/');
  const kind = extname(name);
  if ((kind !== '.js' && kind !== '.css') || LEFT_OUT.has(name.split('/')[0])) continue;
  const source = readFileSync(file);
  const small = kind === '.js' ? js(name, source) : css(name, source);
  if (small.length > source.length * WORTH) continue;
  mkdirSync(dirname(join(out, name)), { recursive: true });
  writeFileSync(join(out, name), small);
  sums[name] = createHash('sha256').update(source).digest('hex');
  before += source.length;
  after += small.length;
}
writeFileSync(join(out, 'small.json'), `${JSON.stringify(sums, null, 1)}\n`);
console.log(
  `small-static: ${Object.keys(sums).length} files, ${(before / 1e6).toFixed(1)} MB -> ${(after / 1e6).toFixed(1)} MB`,
);
