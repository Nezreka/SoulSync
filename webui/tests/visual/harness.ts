import type { Page } from '@playwright/test';

import { getResponse, type RequestHandler } from 'msw';
import { existsSync, readFileSync } from 'node:fs';
import { extname, resolve } from 'node:path';

const WEBUI = process.cwd();
const STATIC = resolve(WEBUI, 'static');
/** a file under /static as the server sends it: the build's copy without
 *  comments when there is one (core/webui/small_static.py) */
export function staticFile(name: string): string {
  const small = resolve(STATIC, 'dist/small', name);
  return /\.(js|css)$/.test(name) && existsSync(small) ? small : resolve(STATIC, name);
}

/** A made-up origin: every request to it is answered by `installShell`. */
export const ORIGIN = 'http://soulsync.visual';

const MIME: Record<string, string> = {
  '.css': 'text/css',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.html': 'text/html',
};

type Manifest = Record<string, { file: string; css?: string[]; imports?: string[] }>;

/** core/webui/assets.py _page_keys: the page a path opens and the frames around it */
function pageKeys(manifest: Manifest, path: string): string[] {
  const asked = path.split('/').filter(Boolean);
  const frames: [number, string][] = [];
  let best: [string, string] | null = null;
  for (const key of Object.keys(manifest)) {
    const name = /^src\/routes\/(.+)\.tsx\?tsr-split=component$/.exec(key)?.[1];
    if (!name) continue;
    let parts = name.replaceAll('.', '/').split('/');
    const kind = parts.at(-1) ?? '';
    if (kind === 'route' || kind === 'index') parts.pop();
    parts = parts.map((part) => part.replace(/_+$/, ''));
    if (parts.includes('$') || parts.length > asked.length) continue;
    if (parts.some((part, i) => !part.startsWith('$') && part !== asked[i])) continue;
    if (kind === 'route' && parts.length) frames.push([parts.length, key]);
    else if (parts.length === asked.length) {
      const fit = parts.map((part) => (part.startsWith('$') ? '0' : '1')).join('');
      if (!best || fit > best[0]) best = [fit, key];
    }
  }
  const keys = frames.sort((a, b) => a[0] - b[0]).map(([, key]) => key);
  return best ? [...keys, best[1]] : keys;
}

function viteAssets(placement: 'head' | 'body', path?: string, first = false) {
  const manifestPath = resolve(STATIC, 'dist/.vite/manifest.json');
  const manifest = JSON.parse(readFileSync(manifestPath, 'utf8')) as Manifest;
  const entry = manifest['src/app/main.tsx'];
  if (placement === 'head') {
    // core/webui/assets.py: modulepreload the entry and its static imports, and
    // link their stylesheets too, a shared chunk's before the entry's own, and
    // the same for the page being opened
    const files: string[] = [];
    const styles: string[] = [];
    const walk = (key: string) => {
      const meta = manifest[key];
      if (!meta || files.includes(meta.file)) return;
      files.push(meta.file);
      for (const child of meta.imports ?? []) walk(child);
      for (const css of meta.css ?? []) if (!styles.includes(css)) styles.push(css);
    };
    walk('src/app/main.tsx');
    if (path) for (const key of pageKeys(manifest, path)) walk(key);
    return [
      ...files.map((file) => `<link rel="modulepreload" href="/static/dist/${file}">`),
      ...styles.map((css) => `<link rel="stylesheet" href="/static/dist/${css}">`),
      first ? `<script type="module" async src="/static/dist/${entry.file}"></script>` : '',
    ].join('\n');
  }
  if (first) return '';
  return `<script type="module" src="/static/dist/${entry.file}"></script>`;
}

/** Render webui/index.html the way Flask would, with default appearance settings. */
/** first: /player opened by somebody signed in (web_server.py player_first) */
export function renderIndex(path?: string, first = false) {
  // Use the English shell catalogs Flask embeds before the first paint.
  const resources = Object.assign(
    {},
    ...['common', 'nav', 'shell'].map((ns) =>
      JSON.parse(readFileSync(resolve(WEBUI, 'src/i18n/locales/en', ns + '.json'), 'utf8')),
    ),
  );
  const ctx: Record<string, string> = {
    shell_lang: 'en',
    words_script: `data:text/javascript,${encodeURIComponent(
      `window.__I18N__ = ${JSON.stringify({ language: 'en', resources })};`,
    )}`,
    '(sides_off or []) | tojson': '[]',
    '(music_only_server or false) | tojson': 'false',
    'request.script_root': '',
    initial_accent_color: '#1db954',
    initial_accent_rgb: '29, 185, 84',
    initial_accent_light_rgb: '42, 255, 116',
    initial_accent_neon_rgb: '133, 255, 178',
    initial_accent_on_light_rgb: '21, 128, 61',
    initial_on_accent_rgb: '0, 0, 0',
    'initial_particles_enabled | tojson': 'false',
    'initial_worker_orbs_enabled | tojson': 'false',
    'initial_reduce_effects | tojson': 'false',
    'initial_max_performance | tojson': 'false',
    'profile_gate_rules | tojson': 'null',
    // the signed-in profile the shell boots with: none in the screenshots
    'boot_profile | tojson': 'null',
    '(player_first or false) | tojson': String(first),
    soulsync_base_version: '0.0.0',
    // web_server.py's build id meta tag (a fixed value: screenshots must not change per build)
    soulsync_build: 'visual-test',
  };
  const flags: Record<string, boolean> = {
    initial_reduce_effects: false,
    initial_max_performance: false,
    'not initial_particles_enabled or initial_reduce_effects': true,
  };
  let html = readFileSync(resolve(WEBUI, 'index.html'), 'utf8');
  html = html.replace(/\{%\s*include '([^']+)'\s*%\}/g, (_, file) =>
    readFileSync(resolve(WEBUI, file), 'utf8'),
  );
  html = html.replace(/\{%\s*if (.+?)\s*%\}([\s\S]*?)\{%\s*endif\s*%\}/g, (_, cond, body) => {
    if (!(cond in flags)) throw new Error(`visual harness: unknown template condition: ${cond}`);
    return flags[cond] ? body : '';
  });
  // core/webui/assets.py hold_manager_scripts
  html = html.replace(
    /\{%\s*filter manager_scripts\(player_first\)\s*%\}([\s\S]*?)\{%\s*endfilter\s*%\}/g,
    (_, scripts: string) =>
      first ? scripts.replace(/<script src=/g, '<script type="text/manager" data-src=') : scripts,
  );
  html = html.replace(/\{\{\s*url_for\('static', filename='([^']+)'[^}]*\}\}/g, '/static/$1');
  html = html.replace(/\{\{\s*vite_assets\('(head|body)'[^)]*\)\|safe\s*\}\}/g, (_, p) =>
    viteAssets(p, path, first),
  );
  html = html.replace(/\{\{\s*(.+?)\s*\}\}/g, (_, expr) => {
    const key = /^t\('([\w.]+)'\)$/.exec(expr)?.[1];
    if (key) {
      let value: unknown = resources;
      for (const part of key.split('.')) {
        if (!value || typeof value !== 'object')
          throw new Error(`visual harness: invalid translation: ${key}`);
        value = (value as Record<string, unknown>)[part];
      }
      if (typeof value !== 'string') throw new Error(`visual harness: missing translation: ${key}`);
      return value
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
    }
    if (!(expr in ctx)) throw new Error(`visual harness: unknown template expression: ${expr}`);
    return ctx[expr];
  });
  return html;
}

/**
 * Serve the whole app from disk, with no server and no network.
 *
 * - documents get the rendered index.html, so any path boots the shell
 * - /static/* comes from webui/static (the Vite build lands in static/dist)
 * - every other same-origin request is offered to `handlers`, the same MSW
 *   `http.*` handlers the vitest route tests use; unmatched ones get `{}`,
 *   which every page already treats as "nothing here yet"
 * - anything off-origin (cover art, fonts, CDNs) is aborted
 *
 * Returns the /static/ paths that weren't on disk. A missing bundle (say
 * dist/shell.js after a bare `vite build`) still boots a page that looks
 * nearly right, so the spec fails on any of these rather than on a pixel diff.
 */
export async function installShell(page: Page, handlers: RequestHandler[] = []): Promise<string[]> {
  const missing: string[] = [];
  await page.route(/.*/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== ORIGIN) return route.abort();
    if (request.resourceType() === 'document') {
      return route.fulfill({ body: renderIndex(url.pathname), contentType: 'text/html' });
    }
    const path = decodeURIComponent(url.pathname);
    if (path.startsWith('/static/')) {
      const file = staticFile(path.slice('/static/'.length));
      try {
        const body = readFileSync(file);
        const contentType = MIME[extname(file)] ?? 'application/octet-stream';
        return route.fulfill({ body, contentType });
      } catch {
        missing.push(path);
        return route.fulfill({ status: 404, body: '' });
      }
    }
    if (path.startsWith('/socket.io/')) return route.abort();
    const mocked = await getResponse(
      handlers,
      new Request(url, {
        method: request.method(),
        headers: request.headers(),
        body: ['GET', 'HEAD'].includes(request.method())
          ? undefined
          : (request.postData() ?? undefined),
      }),
    );
    if (mocked) {
      return route.fulfill({
        status: mocked.status,
        headers: Object.fromEntries(mocked.headers),
        body: Buffer.from(await mocked.arrayBuffer()),
      });
    }
    if (request.resourceType() === 'image') return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ json: {} });
  });
  return missing;
}
