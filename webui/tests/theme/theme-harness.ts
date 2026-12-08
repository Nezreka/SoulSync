import type { Page } from '@playwright/test';

import { getResponse, type RequestHandler } from 'msw';
import { existsSync, readFileSync } from 'node:fs';
import { extname, resolve } from 'node:path';

import { ORIGIN, renderIndex } from '../visual/harness';

/**
 * The visual harness (tests/visual/harness.ts), plus artwork: the theme shots
 * have to show artwork-led pages as they really look, so every null image
 * field in a mocked response gets a generated cover, and image requests
 * (same origin or not) are answered with one. Unmatched api calls are logged
 * so a page's missing fixtures are easy to find.
 */

/** tests/theme/.local.json may point at another static dir (a before-build, for a diff) */
const LOCAL = resolve(process.cwd(), 'tests/theme/.local.json');
export const local: { static?: string; out?: string } = existsSync(LOCAL)
  ? JSON.parse(readFileSync(LOCAL, 'utf8'))
  : {};
const STATIC = resolve(process.cwd(), local.static ?? 'static');
const MIME: Record<string, string> = {
  '.css': 'text/css',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.html': 'text/html',
};

function hash(text: string) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

// hand-picked palettes, so the covers read like real record sleeves
const PALETTES = [
  ['#0f172a', '#f97316', '#fde68a'],
  ['#1e1b4b', '#a78bfa', '#f0abfc'],
  ['#052e16', '#22c55e', '#bbf7d0'],
  ['#450a0a', '#ef4444', '#fecaca'],
  ['#0c4a6e', '#38bdf8', '#e0f2fe'],
  ['#3b0764', '#e879f9', '#fbcfe8'],
  ['#1c1917', '#d6d3d1', '#fafaf9'],
  ['#422006', '#f59e0b', '#fef3c7'],
  ['#083344', '#2dd4bf', '#ccfbf1'],
  ['#18181b', '#f43f5e', '#ffe4e6'],
  ['#172554', '#60a5fa', '#fef08a'],
  ['#14532d', '#a3e635', '#ecfccb'],
];

/** A deterministic abstract cover for a seed. */
export function coverSvg(seed: string, wide = false) {
  const h = hash(seed);
  const [bg, mid, hi] = PALETTES[h % PALETTES.length];
  const w = wide ? 1600 : 600;
  const ht = wide ? 900 : 600;
  const cx = 20 + (h % 60);
  const cy = 20 + ((h >> 8) % 60);
  const r = 28 + ((h >> 16) % 30);
  const style = (h >> 4) % 3;
  const shape =
    style === 0
      ? `<circle cx="${cx}%" cy="${cy}%" r="${r}%" fill="url(#g2)"/>`
      : style === 1
        ? `<rect x="${cx - 20}%" y="${cy - 25}%" width="${r + 10}%" height="${r + 20}%" rx="4%" fill="url(#g2)" transform="rotate(${(h % 40) - 20} ${w / 2} ${ht / 2})"/>`
        : `<path d="M0 ${ht * 0.7} C ${w * 0.3} ${ht * 0.4}, ${w * 0.6} ${ht}, ${w} ${ht * 0.55} L ${w} ${ht} L 0 ${ht} Z" fill="url(#g2)"/>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${ht}" viewBox="0 0 ${w} ${ht}">
<defs>
<radialGradient id="g1" cx="${100 - cx}%" cy="${100 - cy}%" r="90%"><stop offset="0" stop-color="${mid}" stop-opacity=".85"/><stop offset="1" stop-color="${bg}"/></radialGradient>
<linearGradient id="g2" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${hi}"/><stop offset="1" stop-color="${mid}" stop-opacity=".6"/></linearGradient>
</defs>
<rect width="100%" height="100%" fill="${bg}"/><rect width="100%" height="100%" fill="url(#g1)"/>${shape}
<circle cx="${(h >> 3) % 100}%" cy="${(h >> 11) % 100}%" r="6%" fill="${hi}" opacity=".5"/>
</svg>`;
}

const IMAGE_KEY =
  /(^|_)(image|img|thumb|thumbnail|cover|art|artwork|poster|backdrop|banner|photo|avatar|fanart|picture)(_?url|_path|_large|_small)?$/i;

/** Fill null/empty image fields with mock art urls, seeded by the object's name. */
function addArt(value: unknown, seed = 'x'): unknown {
  if (Array.isArray(value)) return value.map((v, i) => addArt(v, `${seed}-${i}`));
  if (!value || typeof value !== 'object') return value;
  const obj = value as Record<string, unknown>;
  const name = String(obj.name ?? obj.title ?? obj.artist_name ?? obj.album_name ?? obj.id ?? seed);
  const out: Record<string, unknown> = {};
  for (const [key, v] of Object.entries(obj)) {
    if (IMAGE_KEY.test(key) && v === null && !/remote|local|fallback/i.test(key)) {
      const wide = /backdrop|banner|fanart/i.test(key);
      out[key] = `/mock-art/${encodeURIComponent(name)}${wide ? '?wide=1' : ''}`;
    } else out[key] = addArt(v, `${name}-${key}`);
  }
  return out;
}

export async function installThemeShell(
  page: Page,
  handlers: RequestHandler[],
  unmatched: string[],
  opts: { theme: string },
) {
  let index = renderIndex();
  if (local.static) {
    // renderIndex names the bundle from webui/static's manifest; swap in the other build's names
    const entry = (dir: string) =>
      JSON.parse(readFileSync(resolve(dir, 'dist/.vite/manifest.json'), 'utf8'))['src/app/main.tsx'];
    const cur = entry(resolve(process.cwd(), 'static'));
    const other = entry(STATIC);
    index = index.replace(cur.file, other.file);
    (cur.css ?? []).forEach((css: string, i: number) => (index = index.replace(css, other.css[i])));
  }
  // the theme is applied before first paint, as the server will do it
  index = index.replace('<html', `<html data-theme="${opts.theme}"`);
  await page.route(/.*/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.resourceType() === 'image' && (url.origin !== ORIGIN || url.pathname.startsWith('/mock-art/'))) {
      const wide = url.searchParams.has('wide') || /backdrop|fanart|banner/.test(url.pathname);
      return route.fulfill({ body: coverSvg(url.pathname + url.search, wide), contentType: 'image/svg+xml' });
    }
    if (url.origin !== ORIGIN) return route.abort();
    if (request.resourceType() === 'document') {
      return route.fulfill({ body: index, contentType: 'text/html' });
    }
    const path = decodeURIComponent(url.pathname);
    if (path.startsWith('/mock-art/')) {
      return route.fulfill({ body: coverSvg(path + url.search, url.searchParams.has('wide')), contentType: 'image/svg+xml' });
    }
    if (path.startsWith('/static/')) {
      const file = resolve(STATIC, path.slice('/static/'.length).split('?')[0]);
      try {
        return route.fulfill({ body: readFileSync(file), contentType: MIME[extname(file)] ?? 'application/octet-stream' });
      } catch {
        return route.fulfill({ status: 404, body: '' });
      }
    }
    if (path.startsWith('/socket.io/')) return route.abort();
    const mocked = await getResponse(
      handlers,
      new Request(url, {
        method: request.method(),
        headers: request.headers(),
        body: ['GET', 'HEAD'].includes(request.method()) ? undefined : (request.postData() ?? undefined),
      }),
    );
    if (mocked) {
      const type = mocked.headers.get('content-type') ?? '';
      let body = Buffer.from(await mocked.arrayBuffer());
      if (type.includes('json')) {
        try {
          body = Buffer.from(JSON.stringify(addArt(JSON.parse(body.toString('utf8')))));
        } catch {
          /* not json after all */
        }
      }
      return route.fulfill({ status: mocked.status, headers: Object.fromEntries(mocked.headers), body });
    }
    if (request.resourceType() === 'image') {
      return route.fulfill({ body: coverSvg(path), contentType: 'image/svg+xml' });
    }
    unmatched.push(`${request.method()} ${path}${url.search}`);
    return route.fulfill({ json: {} });
  });
}
