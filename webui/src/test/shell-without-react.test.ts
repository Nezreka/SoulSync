import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, normalize } from 'node:path';
import { expect, it } from 'vitest';

/**
 * The menu's script (src/shell, static/dist/shell.js) runs as a plain script
 * before the app. React in it means "process is not defined" and a menu that
 * does nothing, and it only shows in a real browser: a settings helper the
 * script shares pulled it in once (#3051).
 */
const IMPORT = /^(?:import|export)(\s+type)?\s[^;'"]*?from\s+'([^']+)'|^import\s+'([^']+)'/gm;

function fileOf(spec: string, from: string): string | null {
  const base = spec.startsWith('@/')
    ? join('src', spec.slice(2))
    : normalize(join(dirname(from), spec));
  for (const end of ['', '.ts', '.tsx', '/index.ts', '/index.tsx']) {
    const file = base + end;
    if (existsSync(file) && statSync(file).isFile()) return file;
  }
  return null;
}

it('nothing the menu script imports brings React along', () => {
  const via = new Map<string, string>([['src/shell/index.ts', '']]);
  const packages = new Map<string, string>();
  const queue = [...via.keys()];
  for (let file = queue.pop(); file; file = queue.pop()) {
    if (!/\.tsx?$/.test(file)) continue;
    for (const [, type, from, bare] of readFileSync(file, 'utf8').matchAll(IMPORT)) {
      const spec = from ?? bare;
      if (type) continue;
      if (!spec.startsWith('.') && !spec.startsWith('@/')) {
        if (!packages.has(spec)) packages.set(spec, file);
        continue;
      }
      const next = fileOf(spec, file);
      if (next && !via.has(next)) {
        via.set(next, file);
        queue.push(next);
      }
    }
  }
  // it follows the imports at all
  expect(via.size).toBeGreaterThan(30);
  const chain = [];
  for (let at = packages.get('react'); at; at = via.get(at)) chain.push(at);
  expect(chain, 'react comes in through these files').toEqual([]);
});
